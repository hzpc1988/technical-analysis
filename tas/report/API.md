# Report API —— 报告层实现契约（给施工方）

> 目标：**单文件 HTML**（双击即开、不联网、无外部资源），版面由“可注册段落”拼装；
> 以后接基本面/基金/资金面时，新维度注册自己的段落即可，报告核心不改。
> 终端摘要 `render_text` 供 CLI 输出，风格克制、不使用 emoji。

## 1. `tas/report/base.py`

```python
@dataclass
class SectionContext:
    section_id: str
    title: str = ""
    candidate: Candidate | None = None
    dimension: DimensionResult | None = None
    readings: dict = field(default_factory=dict)   # technical 维度的 readings
    manifest: RunManifest | None = None
    spec: object | None = None
    options: dict = field(default_factory=dict)

class SectionRenderer(ABC):
    section_id: str
    title: str
    order: int = 100
    @abstractmethod
    def render(self, ctx: SectionContext) -> str: ...   # 返回 HTML 片段，文本必须 html.escape
```

- 渲染器注册到 `tas.registry.REPORT_SECTIONS`（`register(section_id, renderer_instance)`）；
- 未注册的 section_id → **通用兜底渲染器**（`generic.dimension`）：把维度 evidence / factors /
  readings 前几层转表格，并标注“无专用渲染器（向下兼容）”；**不许整页报错**。

## 2. `tas/report/format.py`

纯函数，统一数字与样式，避免各段落各写一套：

```python
def esc(s) -> str                      # html.escape
def fmt_num(x, digits=2, dash="—") -> str
def fmt_pct(x, digits=2, dash="—") -> str
def fmt_ratio(x, digits=2, dash="—") -> str
def dir_chip(direction: int) -> str    # 向上/向下/无方向 + class
def badge(text, kind="") -> str
def table(headers: list[str], rows: list[list[str]], *, cls="") -> str
```

- 所有 NaN/None 显示为 `—`（**不显示 nan / None**）；
- 涨跌/方向颜色只用 CSS class（`up`/`down`/`flat`），不内联随机色。

## 3. 内置段落（`tas/report/sections.py`，注册到 REPORT_SECTIONS）

| section_id | 标题 | 输入 | 内容 |
|---|---|---|---|
| `global.header` | — | candidate/manifest/spec | 标题、标的、as_of、生成时间、规格 id/版本、**合成数据横幅**（`meta["data_synthetic"]`）、降级横幅 |
| `global.verdict` | 结论摘要 | candidate+technical | 综合分/排名（仅选股结果，单标的分析不展示）、四层方向、共振、力度要点（段/势 状态与 ratio）、数据截止日；无建议措辞 |
| `technical.summary` | 技术面总览 | readings | 四层方向/8 类/离差/离差和/均离差/本段/翻转/力度状态 一张表 |
| `technical.ma` | 均线读数 | readings | 四层 F/M/S 数值 + F−S 乖离%、M−S 乖离%、排列 |
| `technical.alignment` | 均线多头条件 | readings.ma_alignment | 甲方 JX：32N/64N/128N/256N 逐档 active/状态/MA1/MA2/MA4/慢线参考/区间持续 |
| `technical.levels` | 四级方向与离差 | readings | 逐层：方向、b/c/a、DEV/SUM_DEV/MEAN_DEV、本段 W、动量、valid |
| `technical.strength` | 力度比较 | readings.strength | 逐层 power、ratio_prev_same、ratio_prev_opposite、momentum、state、flags；附口径说明一句（阈值来自 spec） |
| `technical.divergence` | 力度比较 · 背离 | readings.divergences | 背离 v2：底（甲方原式）+ 顶（镜像）；每档方向/是否背离/离差和/前极值/距父层极值根数/状态/DEV 参考；附配置指纹 |
| `technical.segments` | 最近 8 类区间 | readings.segments | 每层最近 3 段：区间日期、标签、根数、涨跌%、均离差、power |
| `technical.evidence` | 证据与降级 | dimension | evidence 列表 + degraded 列表（降级必须可见，不许藏） |
| `global.manifest` | 运行清单 | manifest | 版本/契约/规格/维度版本/数据源/指纹/降级/备注 表格 |
| `global.disclaimer` | 口径与免责 | — | 口径文档路径（`定义/`）、技能版本、免责声明（不构成投资建议） |

## 4. technical 维度 readings 契约（渲染输入，必须与此一致）

```python
{
  "group_set": "第1组", "N": 1.0,
  "spec_id": "technical-default", "spec_version": 1,
  "levels": {"分型": LevelReading.as_dict(), "笔": ..., "段": ..., "势": ...},
  "strength": StrengthProfile.as_dict(),      # 含 levels/resonance/resonance_dir/alignment_with_shi/composite/spec_version/notes
  "segments": {"分型": [SegmentPower.as_dict(), ...最多3条，最新在最后], ...},
  "bars": {"count": int, "first_date": str, "last_date": str, "source": str,
           "adjust": str, "as_of": str},
  "alignment": {"with_shi": int, "all_up": bool, "all_down": bool},
}
```

LevelReading 字段见 `tas/contracts/results.py`；SegmentPower 字段亦同。
**渲染层只读契约字段，不假设 dict 里有额外键**（缺失显示 `—`）。

## 5. `tas/report/html.py`

```python
def render_report(
    items,                      # Candidate | ScreenResult | Sequence[Candidate]
    out_path: str | Path,
    *, manifest: RunManifest | None = None,
    spec=None, title: str = "", generated_at: str | None = None,
) -> Path
```

- **单标的**（Candidate）：header → verdict → technical.* → manifest → disclaimer；
- **选股结果**（ScreenResult 或 list[Candidate]）：header（含规格与样本数）→ 选中清单表
  （排名/代码/名称/分数/四层方向/力度状态/证据一句）→ 每个入选标的一张紧凑读数卡
  （四层方向 + 力度 + 8 类区间，最多前 10 个，其余给 CSV 路径提示）→ manifest → disclaimer；
- 版面要求：`<meta charset="utf-8">`、内联 `<style>`、`<title>` 含技能名与日期；
  无任何 `http://` / `https://` 资源引用（测试会断言）；表格可横向滚动；
- 数字格式：价格 2 位、离差 2 位、百分比 2 位、比例 2 位；NaN → `—`；
- 确定性：同一输入两次生成字节一致（除 `generated_at` 可在调用时固定；测试固定它）；
- 文件大小：单标的 < 300KB。

## 6. `tas/report/text.py`

```python
def render_text(candidate: Candidate) -> str
```
- 终端摘要（≤ 40 行）：标的与数据截止日、综合分、四层方向一行、共振、段/势 力度状态与
  同向力度比、关键证据 3–5 条、降级项（若有，必须显示“样本不足/数据降级”提示）；
- 不用 emoji；中文对齐用普通空格；被 CLI 调用。

## 7. `tas/report/__init__.py`

导出 `render_report` / `render_text` / `SectionContext` / `register_builtin_sections()`；
`__init__` 不在 import 时做重活（注册由 bootstrap 触发），避免循环依赖。

## 8. 测试要求（report 写域内，全部离线）

- `tests/test_report_format.py`：数字/百分比/NaN/None 格式化、HTML 转义（`<script>` 注入必被转义）。
- `tests/test_report_sections.py`：内置段落对伪造 readings 渲染；缺字段不崩（显示 `—`）；
  未注册 section_id 走通用兜底。
- `tests/test_report_html.py`：生成文件存在；含 `<meta charset="utf-8">`；**不含 http(s) 外链**；
  含“合成数据”横幅（data_synthetic=True 时）；含降级项；单标的与选股两种形态；
  固定 generated_at 两次渲染字节一致。
- `tests/test_report_text.py`：文本摘要含方向/分数/降级提示，无 emoji。
- 测试自造 `Candidate + DimensionResult`，不依赖 engine/data/pipeline。
