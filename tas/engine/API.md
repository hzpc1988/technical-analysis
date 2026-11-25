# Engine API —— 计算内核实现契约（给施工方）

> 本文是 `tas/engine/**` 的**接口契约**。实现必须逐条满足；口径以
> `定义/分型笔段势-均线组-方向-力度.md` 为唯一依据，代码与定义冲突时改代码。
> `vendor/tdx_quant/fenxingbiduanshi.py` 是 v10 基线实现，
> `vendor/tdx_quant/` 是同一份基线副本，用于**逐字段对拍**。

## 0. 总原则

1. **纯函数**：engine 不读文件、不联网、不写全局状态、不打印；输入 numpy/pandas，返回 numpy/pandas/dict。
2. **口径零漂移**：均线组、方向、8 类、离差、分段公式与 v10 基线**逐字节等价**；仅新增“力度”与“按段统计”能力。
3. **确定性**：同一输入多次运行结果完全一致；不依赖当前日期（除非显式传入）。
4. **无未来函数**：第 i 根读数只依赖 ≤ i 根数据（引擎天然满足，测试要证明“截断不变性”）。
5. 不得引入 numpy/pandas 之外的运行时依赖。
6. 中文注释与错误信息；不打印 emoji（Windows 管道兼容）。

## 1. `tas/engine/indicators.py`

```python
def ma(x, n) -> np.ndarray
```

- 语义同基线 `indicators.py`：`MA(X, N)`，简单移动平均；
- `N<=0` → 全 NULL；**样本不足 N 根 → NULL（NaN）**，不允许用已有样本凑值；
- 支持 n 为标量或与 x 等长的数组（基线行为原样保留）。

## 2. `tas/engine/resample.py`

```python
def to_bars(df: pd.DataFrame, n: int) -> pd.DataFrame
```

- 语义同基线 `resample.py`：每 n 根合成一根；open 取首、high 取 max、low 取 min、close 取末、
  volume/amount 求和；时间取组内第一根；`n<1` 抛 ValueError；保留 `df.attrs`。

## 3. `tas/engine/fenxingbiduanshi.py`

三组固定都算；组名接受别名：第1组=默认组/标准组，第2组=2倍组/两倍组，第3组=4倍组/四倍组。
报告/工具用 `GROUP_LABELS` 展示「第1组（默认/标准组）」等；`normalize_group_set()` 负责别名归一。

（基线逐行移植）

必须导出（名称与语义与基线一致）：

```python
GROUP_ORDER = ("分型", "笔", "段", "势")
GROUP_BASE: dict[str, int]            # {"1N": 1, "2N": 2, ..., "256N": 256}
GROUP_SETS: dict[str, dict[str, int]] # 第1/2/3组 → 分型/笔/段/势 的 p
GROUP_SPEC: dict[str, dict]           # 各均线组的 fast/mid/slow
REL_EPS = 1e-9

def lines_by_base(close, s, N=1.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]
def lines(close, group, N=1.0, set_="第1组") -> tuple[...]
def signs(f, m, s) -> dict[str, np.ndarray]        # b / c / a
def direction(f, m, s) -> np.ndarray                # 锁存方向，开头为 0
def direction_bar(f, m, s) -> np.ndarray            # 对拍用
def perm(f, m, s) -> str
def state_name(f, m, s, d) -> str
def dev_series(f, m, s, d) -> dict[str, np.ndarray] # DEV / SUM_DEV / MEAN_DEV / WINDOW
def analyze(df, N=1.0, set_="第1组") -> dict[str, GroupState]
def resonance(states) -> str
def class_series(close, group, N=1.0, set_="第1组") -> np.ndarray
def segments(close, group, N=1.0, set_="第1组") -> pd.DataFrame
```

- `GroupState` dataclass 字段与基线一致（group/p/f/m/s/b/c/a/direction/bars_since_flip/flips/dev/sum_dev/mean_dev/momentum/valid + dir_txt/perm/state_txt/as_dict）。
- 判等相对容差 `REL_EPS=1e-9`；`analyze` 的 momentum 口径与基线一致。
- **新增**（不破坏基线）：`analyze` 保持原签名；额外提供
  `level_readings(df, N=1.0, set_="第1组") -> dict[str, GroupState]`（等价 analyze，语义更明确）。

## 4. `tas/engine/strength.py` —— 力度（v1 基线，待甲方迭代）

力度是**段级**概念：方向翻转后进入新段，段结束时比较“这一段比上一段更猛还是更弱”。
所有阈值从 `spec` 读取，spec 字段见 `spec/strength/default.json`；实现必须允许覆盖。

### 4.1 段统计

```python
def segment_stats(df, level, N=1.0, set_="第1组") -> pd.DataFrame
```

按 8 类标签（`state_name`，含方向）连续区间切段，逐段输出：

| 列 | 定义 |
|---|---|
| `level` | 分型/笔/段/势 |
| `direction` | 段末方向 +1/−1（段内方向恒定） |
| `start_pos` / `end_pos` | 位置（0 基，含端点） |
| `start_date` / `end_date` | 日期（YYYY-MM-DD，来自 df.index） |
| `bars` | 本段根数 W（含翻转当根） |
| `label` | 8 类标签，如 `F>M>S·向上` |
| `change_pct` | 段内末收相对段首收的涨跌幅（%），单根段为 0 |
| `dev_last` | 段末一根的 DEV |
| `sum_dev` | 段内 ∑DEV（口径同基线：含翻转当根） |
| `mean_dev` | `sum_dev / bars` |
| `mean_dev_rel` | `abs(mean_dev) / abs(S_end)`；`S_end` 为段末慢线值；`S_end` 非有限或 `<1e-12` 时为 NaN |
| `is_current` | 是否是最后一根所在段 |

### 4.2 力度读数

```python
DEFAULT_STRENGTH_SPEC: dict  # 与 spec/strength/default.json 的 "params" 对应
def strength_last(df, level, N=1.0, set_="第1组", spec=None) -> dict
def strength_profile(df, N=1.0, set_="第1组", spec=None) -> dict
```

`strength_last` 返回（对某一层）：

```python
{
  "level": "段",
  "direction": 1,
  "power": 0.0321,                 # 当前段 |mean_dev_rel|
  "power_prev_same": 0.0410,       # 上一个同向段的 power（无 → None）
  "ratio_prev_same": 0.78,         # power / power_prev_same（无/分母为0 → None）
  "power_prev_opposite": 0.0500,
  "ratio_prev_opposite": 0.64,
  "momentum": "衰减",              # 段内 |MEAN_DEV| 逐根变化，口径同基线
  "state": "中",                  # 见 4.3
  "flags": ["同向力度衰减"],        # 见 4.4
  "spec_version": "1",
  "segments": 12,                  # 参与比较的段数
}
```

`strength_profile` 返回：

```python
{
  "levels": {"分型": {...}, "笔": {...}, "段": {...}, "势": {...}},
  "resonance": "四项同向",         # 四层方向全等且非 0；任一为 0 → "含无方向"；否则 "分歧"
  "resonance_dir": 1,             # 四项同向时的方向；否则 0
  "alignment": {"with_势": 3},    # 与“势”同向的层级数（0–4，含蓄势自身）
  "notes": [],                    # 降级说明（如某层无方向）
  "spec_version": "1",
}
```

### 4.3 力度状态分档（基线阈值，spec 可覆盖）

以 `ratio_prev_same` 为准：

| 条件 | state |
|---|---|
| 无同向前段 / ratio 为 None | `—` |
| ratio ≥ `very_strong_ratio`（默认 1.5） | `极强` |
| ratio ≥ `strong_ratio`（默认 1.2） | `强` |
| ratio ≥ `weak_ratio`（默认 0.8） | `中` |
| ratio ≥ `very_weak_ratio`（默认 0.5） | `弱` |
| 其余 | `极弱` |

### 4.4 flags（基线规则，spec 可覆盖/关闭）

- `力度增强`：max(momentum over 四层中 段/势) == 增强…（实现按单层：该层 momentum == "增强"）
- `力度衰减`：该层 momentum == "衰减"
- `同向力度衰减`：`ratio_prev_same` 不为 None 且 < `weak_ratio` 且 momentum == "衰减"
- `反向力度占优`：`ratio_prev_opposite` 不为 None 且 > `strong_ratio`
- `段偏短`：当前段 `bars` < `min_segment_bars`（默认 3），标记“样本偏短，力度比较仅作描述”

处理无方向（direction==0）或段不存在时：返回各数值为 None、state=`—`、flags 含 `无方向`，**不得抛异常**。

## 5. `tas/engine/audit/` —— 三路互证（基线移植 + 适配）

- `ref.py`：公式直译，一行公式对一行 Python（均线 `math.fsum`）；
- `exact.py`：`Fraction` 精确有理数求平均、整数交叉相乘比较；
- `check.py`：命令行三路互证，主实现 vs 直译、直译 vs 精确值；
- `verify_full.py`：对一批标的逐根核对五项检验（同侧却配反向 / 分居却改向 / 翻转当根非同时同侧 / 截断重算方向变动 / 两套实现差异），适配 `BarFrame` 输入或 `DataFeed` 回调。
- **对拍基线**：`vendor/tdx_quant/fenxingbiduanshi.py`。新增 `tests/test_engine_parity.py`：
  用固定种子合成 ≥1200 根 OHLC，对三组、四层逐根对拍 `direction`、`DEV/SUM_DEV/MEAN_DEV`、
  `segments` 的每个字段，**差异必须为 0**。

## 6. 测试要求（engine 写域内）

- `tests/test_engine_indicators.py`：ma 样本不足返回 NaN、n=0、数组 n。
- `tests/test_engine_basics.py`：均线组周期、方向锁存、8 类覆盖全部出现、离差窗口、分段。
- `tests/test_engine_audit.py`：ref/exact/check 三路零差异（小样本，快）。
- `tests/test_engine_parity.py`：vs vendor 零差异（三组全跑；≥1200 根）。
- `tests/test_engine_properties.py`：截断不变性（每次截掉末尾 k 根，前 n−k 根读数不变）、
  翻转当根必为“同时同侧”、方向状态机不变量。
- `tests/test_strength.py`：段统计字段、ratio 计算、无方向/单段边界、spec 覆盖阈值生效。
- 全部离线、确定性、pytest 可收集；不依赖网络。
