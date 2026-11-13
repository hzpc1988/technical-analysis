# 因子层（tas/factors）

> 上游契约见 `tas/screening/API.md` §1–§3 与 `tas/report/API.md` §4；本文件只记录实现口径。

## 1. 分层与依赖

- `base.py`：`Factor` 协议。因子只读 `Candidate`（已算好的维度结果），**不取数、不联网**；
  缺数据返回 `None`（由评分层按缺失策略处理），不许用 0 冒充。
- `normalize.py`：截面归一化纯函数。无随机数、无全局状态，结果确定。
- `technical.py`：7 个技术面内置因子，只读 `candidate.dimensions["technical"].readings`
  （契约见 `tas/report/API.md` §4），缺项时对同语义的原值做兼容回退。
- `builtin.py`：`register_builtin_factors()` 幂等注册到 `tas.registry.FACTORS`；
  第三方因子走 entry point `tas.factors`，核心代码不改。

## 2. 内置因子

| factor_id | direction | 读数来源 | 含义 |
|---|---|---|---|
| `technical.resonance` | +1 | `readings.alignment.with_shi`（回退 `levels` 方向） | 四层方向与势同向层级数 0–4 |
| `technical.shi_direction` | +1 | `readings.levels.势.direction` | 势方向 −1/0/+1 |
| `technical.power_ratio_same` | +1 | `readings.strength.levels.段.ratio_prev_same` | 段同向力度比，无则 None |
| `technical.power_ratio_shi` | +1 | `readings.strength.levels.势.ratio_prev_same` | 势同向力度比，无则 None |
| `technical.momentum` | +1 | 段/势 `momentum` 字符串 | 增强=1 / 持平=0 / 衰减=−1 的均值 |
| `technical.bull_alignment` | +1 | `readings.levels.*.perm` | 四层 `F>M>S` 占比 0–1 |
| `technical.bars_since_flip_shi` | 0 | `readings.levels.势.bars_since_flip` | 势本段根数，仅描述 |

注意：`DimensionResult.factors["momentum"]` 是维度自带的 0–100 状态分，与本模块
`technical.momentum`（−1/0/+1 均值）**不同口径**，因此不做该键回退。
`direction=0` 的因子仅描述；若在规格里给它权重，评分层按“数值大者优先”做分位。

## 3. 归一化口径

- `percentile_rank`：并列取平均秩，`(秩−1)/(n−1)`；`higher_is_better=False` 取反；
  有效样本 < 3 → 全部 `None`；`None`/`NaN`/`inf`/布尔值视为无效样本。
- `winsorize`：线性插值分位缩尾，只处理有限数值，非有限值原样保留。
- `cross_sectional`：按 `direction` 分派当前仅支持 `percentile`；未知方法/方向抛 `ValueError`。

## 4. 测试

`tests/test_factors.py`：并列秩、方向、样本不足、NaN/None、内置因子取值/缺失/回退、
方向 0、幂等注册、协议校验。全部离线、确定性。
