# Screening / Factors API —— 因子与选股管线实现契约（给施工方）

> 原则：**规格（JSON）是数据，代码是引擎**。迭代“选股要求/力度权重”时只改 `spec/`，
> 不改代码；新增能力（新因子/新规则/新维度）走注册表，不改核心分支。
> 基础数据对象一律来自 `tas/contracts`，不得自造 dict 契约。

## 1. `tas/factors/base.py`

```python
class Factor(ABC):
    factor_id: str            # 稳定 id，如 "technical.power_ratio_same"；改名即破坏规格兼容
    dimension: str            # 所属维度 id
    version: str = "1.0.0"
    direction: int = 1        # +1 越大越好 / -1 越小越好 / 0 仅描述（不参与权重时忽略）
    description: str = ""
    @abstractmethod
    def compute(self, candidate: Candidate) -> float | None: ...
    def manifest(self) -> dict
```

- 因子只读 ``Candidate``（已算好的维度结果），**不许自己取数、不许联网**；
- 缺数据返回 ``None``（由评分层按缺失策略处理），不许用 0 冒充；
- 一个因子只输出一个标量；复杂逻辑拆多个因子。

## 2. `tas/factors/normalize.py`

```python
def percentile_rank(values: dict[str, float | None], *, higher_is_better: bool = True) -> dict[str, float | None]
def winsorize(values: dict[str, float], lower: float = 0.01, upper: float = 0.99) -> dict[str, float]
def cross_sectional(values: dict[str, float | None], method: str = "percentile", direction: int = 1) -> dict[str, float | None]
```

- ``percentile_rank``：并列取平均秩；``(秩-1)/(n-1)``；方向 -1 时取反（1−p）；有效样本 < 3 → 全 None；
- 归一化后写入 ``0..1``；**不许跨运行时随机**，无随机数。

## 3. `tas/factors/technical.py` + `builtin.py`

技术面内置因子（读 ``Candidate.dimensions["technical"]`` 的 ``factors``/``readings``）：

| factor_id | direction | 含义 |
|---|---|---|
| `technical.resonance` | +1 | 四层方向与“势”同向的层级数（0–4） |
| `technical.shi_direction` | +1 | 势方向（−1/0/+1） |
| `technical.power_ratio_same` | +1 | 段同向力度比（无则 None） |
| `technical.power_ratio_shi` | +1 | 势同向力度比（无则 None） |
| `technical.momentum` | +1 | 段+势力度动量（增强=1/持平=0/衰减=−1，取均值） |
| `technical.bull_alignment` | +1 | 四层 F>M>S 多头排列占比（0–1） |
| `technical.bars_since_flip_shi` | 0 | 势本段根数（仅描述） |

- 维度未实现/状态 unsupported → 因子返回 None；
- 读 ``readings`` 时用 ``dict.get`` 防御性取值，缺失返回 None，不抛异常；
- ``register_builtin_factors()`` 幂等注册到 ``tas.registry.FACTORS``。

## 4. `tas/screening/spec.py` —— 声明式规格

数据类（全部 ``as_dict()`` 可 JSON 化，给运行清单）：

```python
@dataclass(frozen=True) FilterSpec:  rule_id: str; params: dict
@dataclass(frozen=True) DimensionSpec: dimension_id: str; enabled: bool; spec_path: str|None; config: dict
@dataclass(frozen=True) UniverseSpec: path: str = ""; source: str = "file"
@dataclass(frozen=True) DataSpec: start: str; adjust: str; min_bars: int; as_of: str|None; workers: int = 4
@dataclass(frozen=True) ScoringSpec: policy: str; dimension_weights: dict[str,float]; factor_weights: dict[str,float]; min_dimension_coverage: float
@dataclass(frozen=True) SelectSpec: top_n: int; min_score: float|None
@dataclass(frozen=True) SelectionSpec:
    spec_id: str; spec_version: int; status: str; description: str
    universe: UniverseSpec; data: DataSpec; dimensions: dict[str, DimensionSpec]
    filters: tuple[FilterSpec, ...]; scoring: ScoringSpec; select: SelectSpec
    source_path: str; spec_root: str; notes: tuple[str,...]
```

函数：

```python
def load_selection_spec(path, *, root: str|Path|None = None) -> SelectionSpec
def load_technical_spec(path) -> dict
def load_strength_spec(path) -> dict
def describe_spec(spec: SelectionSpec) -> str
```

- 根目录解析：默认仓库根（`Path(__file__).parents[2]`），所有 ``spec`` 内相对路径相对它；
- 校验：缺少必填键、未知键（报错并给允许集合）、``spec_version`` 不兼容（> SPEC_API_VERSION 报错）、
  ``top_n`` / ``min_bars`` / 权重范围（按启用的维度归一，权重非负）、``enabled=true`` 的维度必须存在于注册表；
- **planned 维度 enabled=true** → 允许但在返回的 spec 上记 warning（`spec.warnings`），
  管线运行时跳过它并把 warning 写进 `ScreenResult.degraded`；
- `load_technical_spec` 把 ``strength_spec`` 路径解析为**参数字典**（inline），供维度直接用；
- `load_strength_spec` 返回 ``params`` 字典 + ``spec_version``；
- 错误一律 ``SpecError``（中文，带文件与字段路径）。

## 5. `tas/screening/rules.py`

```python
@dataclass(frozen=True) RuleOutcome: passed: bool; reason: str = ""
class Rule(ABC):
    rule_id: str; version: str = "1.0.0"; description: str = ""
    @abstractmethod
    def evaluate(self, candidate: Candidate, params: dict) -> RuleOutcome: ...
```

内置规则（全部只看 ``Candidate.meta`` / ``dimensions``，不取数）：

| rule_id | 参数 | 判定 |
|---|---|---|
| `bars.min_bars` | `min_bars` | `meta["bars"] >= min_bars` |
| `bars.recency` | `max_stale_days` | `as_of` 与 `meta["last_date"]` 差 ≤ max_stale_days（as_of 空则跳过） |
| `price.min` | `min_price` | `meta["close"] >= min_price` |
| `technical.resonance` | `direction`(1/-1) | technical 结果的 strength.resonance 四层同向且方向匹配 |
| `technical.level_direction` | `level`("势"), `direction`(1/-1) | 该层方向匹配 |
| `technical.strength_state` | `level`, `min_state`（强/中/弱…映射序） | 力度状态不低于阈值 |

- 规则**不得**修改 Candidate（除返回结果）；未通过原因写中文（进 rejected 明细）；
- 未知 rule_id 在管线启动时抛 ``SpecError``，并列出已注册规则；
- ``register_builtin_rules()`` 幂等注册到 ``tas.registry.RULES``。

## 6. `tas/screening/scoring.py`

```python
def score_candidates(candidates, spec: SelectionSpec, *, factor_registry=None) -> list[Candidate]
```

算法（写死口径，规格只给权重；以后迭代可加 `policy` 分支但必须向后兼容）：

1. 只对 ``rejected_by`` 为空的候选评分；
2. 维度分：``coverage = Σ w_d(有分) / Σ w_d(enabled)``；小于 ``min_dimension_coverage`` → score=None（候选标 `rejected_by=["scoring.coverage"]`）；
3. 注册因子：对每个有效候选 ``factor.compute(candidate)``，按因子 ``direction`` 做截面分位（0–1）；
4. 综合分（0–100）：
   ``score = (Σ_d w_d·score_d + Σ_f w_f·100·p_f) / (Σ_d w_d(有分) + Σ_f w_f(有分))``；
   分母按**本次有值的分项**累计（缺失按权重重归一，与 ``weighted_score`` 一致）；
   全缺失 → score=None（选择阶段记 ``scoring.no_components``）；
5. 排序：score 降序，None 最后；并列按 ``instrument.key`` 升序（保证可复现）；
6. 写回 ``candidate.score``、``candidate.rank``、``candidate.factors``（扁平，key = factor_id，
   值为截面分位 0–1）。

> 实现与本文档的早期草稿曾有一处差异（固定分母 vs 重归一分母），现已统一为**重归一分母**；
> 详细说明见 `tas/screening/README.md` §3。

## 7. `tas/screening/pipeline.py`

```python
def analyze_instruments(
    instruments, hub: ProviderHubProtocol, dimension_configs: dict[str, dict],
    *, as_of: str = "", start: str = "2018-01-01", adjust: str = "qfq",
    enabled: tuple[str,...] = ("technical",), dimensions=None, workers: int = 4,
) -> list[Candidate]

def run_screening(
    spec: SelectionSpec, hub: ProviderHubProtocol, *,
    dimensions=None, factors=None, rules=None, workers: int | None = None,
    now: str | None = None,
) -> ScreenResult
```

`run_screening` 阶段（**顺序固定、每阶段可观测**）：

1. **校验**：规则/维度/因子注册表存在性；规格版本；planned 维度警告；
2. **取池**：`load_universe(spec.universe.path)`；
3. **取数**：逐标的 `hub.get_bars`（优先用 `DataFeed.fetch_many` 若可用；异常标的记为 rejected
   原因 `data.error`，**不中断整批**）；取数并发默认 ``spec.data.workers``；
4. **维度分析**：enabled 维度按注册顺序分析；能力缺失/planned → unsupported；异常 →
   DimensionStatus.ERROR 并写 degraded（**单个标的失败不拖垮整次运行**）；
5. **硬过滤**：按 spec.filters 顺序执行，第一个失败的 rule_id 进 `rejected_by`；
6. **评分排序**：`score_candidates`；
7. **选择**：top_n、min_score；
8. **汇总**：`ScreenResult` + `RunManifest`（code_fingerprint、data_fingerprint、spec 版本、
   维度版本、数据源、降级项、耗时）。

Candidate.meta 约定（规则/报告都依赖，必须写）：

```python
{"bars": int, "first_date": str, "last_date": str, "close": float,
 "source": str, "adjust": str, "as_of": str, "data_synthetic": bool,
 "dimension_status": {dim_id: status.value}, "filter_reasons": {rule_id: reason}}
```

`ScreenResult.degraded`：数据降级 + 维度降级 + planned 维度警告（去重、保序）。
`RunManifest.data_fingerprint` = 各候选 ``key/last_date/bars`` 的稳定哈希；`code_fingerprint`
用 ``tas.contracts.code_fingerprint(Path(tas.__file__).parent)``。

## 8. `tas/screening/outputs.py`

```python
def write_outputs(result: ScreenResult, outdir: str|Path) -> dict[str, Path]
```
- `selected.csv`（utf-8-sig，Excel 友好）：symbol,name,market,score,rank,势/段/笔/分型方向,
  四层力度状态,resonance,key flags,last_date；
- `rejected.csv`：symbol,name,rule_id,reason；
- `results.json`：完整 `ScreenResult.as_dict()`；
- `summary.md`：人读摘要（运行参数、样本数、通过数、Top N 表、降级项）。
- 文件名固定、覆盖写；父目录自动建。

## 9. 测试要求（screening 写域内，全部离线）

- `tests/test_factors.py`：归一化（并列秩、方向、样本不足）、内置因子对伪造 Candidate 的取值/缺失。
- `tests/test_spec.py`：三个样例规格可加载；缺键/未知键/版本过高/planned 维度 warning。
- `tests/test_rules.py`：每条内置规则通过/不通过/边界；未知规则报错。
- `tests/test_scoring.py`：权重归一、覆盖不足、因子分位、并列排序稳定性。
- `tests/test_pipeline.py`：用**伪造 hub + 伪造维度**（注入局部 Registry）跑通
  取数→分析→过滤→评分→选择；单个标的数据异常不中断；planned 维度跳过；determinism。
- `tests/test_outputs.py`：四个文件生成、CSV 表头、JSON 可解析、utf-8-sig。
- 不依赖网络、不依赖 engine/report；pytest 可收集。
