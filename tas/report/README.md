# tas/report —— 报告层（L6）

单文件 HTML 报告 + 终端摘要。版面由**可注册段落**拼装：以后接基本面 / 基金指数 / 资金面时，
新维度注册自己的段落即可，报告核心（`html.py`）不改一行。

实现契约见 [`API.md`](API.md)。

## 对外入口

```python
from tas.report import render_report, render_text, register_builtin_sections

render_report(candidate, "reports/600519_技术面.html", manifest=manifest, spec=spec)
render_report(screen_result, "reports/selected.html", manifest=manifest)  # 或 list[Candidate]
print(render_text(candidate))
```

- 单标的：页头 → 结论摘要 → `technical.*` 段落 → 运行清单 → 口径与免责；
- 选股结果：页头 → 选中清单表 → 前 10 个紧凑读数卡 → CSV 明细路径提示 → 运行清单 → 免责；
- 版面：`<meta charset="utf-8">` + 内联 `<style>`，**无任何 http(s) 外部资源**，双击即开；
- 确定性：固定 `generated_at` 时同一输入两次生成字节一致；NaN/None 一律显示 `—`；
- 降级纪律：`Candidate.meta["data_synthetic"]` → 顶部“合成数据”横幅；
  `DimensionResult.degraded` / `ScreenResult.degraded` → 降级框；降级不隐藏。

## 内置段落（注册到 `tas.registry.REPORT_SECTIONS`）

| section_id | 标题 | 内容 |
|---|---|---|
| `global.header` | — | 标题、标的/样本、数据截止、规格、合成数据与降级横幅 |
| `global.verdict` | 结论摘要 | 综合分/排名、四层方向、共振、段/势力度要点 |
| `technical.summary` | 技术面总览 | 四层方向/8 类/离差/本段/翻转/力度状态一张表 |
| `technical.ma` | 均线读数 | 四层 F/M/S 与 F−S、M−S 乖离%、排列 |
| `technical.levels` | 四级方向与离差 | 方向、b/c/a、DEV/SUM_DEV/MEAN_DEV、W、动量、valid |
| `technical.strength` | 力度比较 | power、同向/反向力度比、动量、状态、flags、口径阈值 |
| `technical.segments` | 最近 8 类区间 | 每层最近 3 段：区间、标签、根数、涨跌%、均离差、power |
| `technical.evidence` | 证据与降级 | evidence 列表 + degraded 列表（显式可见） |
| `global.manifest` | 运行清单 | 版本/契约/规格/维度版本/数据源/指纹/降级/备注 |
| `global.disclaimer` | 口径与免责 | 口径文档路径、技能版本、免责声明 |
| `generic.dimension` | 通用兜底 | 未注册 section 的向下兼容渲染（evidence/factors/readings 转表） |

## 扩展：新维度自定义段落

```python
from tas.report import SectionContext, SectionRenderer
from tas.report.base import register_section
from tas.report.format import esc, table


class FundamentalSummarySection(SectionRenderer):
    section_id = "fundamental.summary"
    title = "基本面摘要"
    order = 30

    def render(self, ctx: SectionContext) -> str:
        dimension = ctx.dimension            # 该维度的 DimensionResult
        rows = [["评分", esc(dimension.score)]]
        return table(["项目", "值"], rows)


register_section(FundamentalSummarySection())   # 幂等；已注册会跳过
```

第三方包也可用 entry point 注册：

```toml
[project.entry-points."tas.report_sections"]
fundamental = "fundamental_skill.sections:register"
```

未注册的 section_id 由 `generic.dimension` 兜底；任何段落渲染异常只降级该段落，
不会让整页报错。

## 测试

`tests/test_report_{format,sections,html,text}.py`，全部离线、自造
`Candidate`/`DimensionResult`，不依赖 engine/data/pipeline。
