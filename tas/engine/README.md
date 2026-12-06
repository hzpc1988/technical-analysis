# tas/engine —— 计算内核实现说明

接口契约见 [`API.md`](API.md)，口径唯一依据是
[`定义/分型笔段势-均线组-方向-力度.md`](../../定义/分型笔段势-均线组-方向-力度.md)。

## 文件

| 文件 | 内容 | 来源 |
|---|---|---|
| `indicators.py` | `ma(x, n)`：简单移动平均，样本不足 N 根为 NaN | v10 基线逐行移植 |
| `resample.py` | `to_bars(df, n)`：每 n 根合成一根 | v10 基线逐行移植 |
| `fenxingbiduanshi.py` | 均线组 / 方向 / 8 类 / 离差 / 分段 / `analyze` | v10 基线逐行移植 + `level_readings` 别名 |
| `strength.py` | `segment_stats` / `strength_last` / `strength_profile` | 新增（v1 基线，阈值读 spec） |
| `divergence.py` | 背离 v2：参考公式为基准（底原式 + 顶镜像）；补偿求和/NaN 掩码/O(n) 窗口/可配置/事件 | 新增（v2，超出通达信实现） |
| `divergence_confluence.py` | 背离档位组合描述（只描述、不设阈值） | 新增（v1） |
| `ma_alignment.py` | 均线多头（参考 JX）：显式区间状态机/容差/精确参考点/逐档状态 | 新增（v1，超出通达信解释器） |
| `audit/ref.py` | 公式直译（`math.fsum`） | v10 基线移植 |
| `audit/exact.py` | `Fraction` 精确有理数 | v10 基线移植 |
| `audit/check.py` | 命令行三路互证 | 基线适配：目录改命令行参数，抽出 `compare_ref` / `compare_exact` |
| `audit/verify_full.py` | 五项检验逐根核对 | 基线适配：抽出 `verify_frame` / `verify_many`，接受 BarFrame / DataFeed |

## 力度口径要点（API §4）

- 段 = **8 类标签**（`state_name`，含方向）的连续区间；`bars` 含段首根。
- `sum_dev` 是段内 DEV 之和；缺线段（开头样本不足、方向未定）留 NaN，不假累加。
- `mean_dev = sum_dev / bars`；`mean_dev_rel = |mean_dev| / |S(段末)|`，
  `S_end` 非有限或 `|S_end| < 1e-12` 为 NaN。
- `power` 即当前段 `mean_dev_rel`；`ratio_* = 当前 power / 前一同向（反向）段 power`，
  无前段或分母为 0 → None。
- `state` 分档只看 `ratio_prev_same`，阈值 `very_strong_ratio` / `strong_ratio` /
  `weak_ratio` / `very_weak_ratio`，标签顺序取 `state_labels`。
- `momentum` 与 `analyze()` 的 momentum 同口径（最后一根 |MEAN_DEV| 相对前一根），
  由测试锁定两者逐项一致。
- 无方向 / 段不存在：数值全 None、`state="—"`、`flags` 含「无方向」，不抛异常。
- spec 覆盖：`strength_last(..., spec=...)` 接受部分参数字典，也接受带顶层 `params`
  的整份 spec；`spec_version` 原样回传（字符串）。`flags` 可用 `flags_enabled=False`
  整体关闭，或用 `enabled_flags` 按条目白名单。
- `flat_eps` / `momentum_eps` 是 v1 的保留参数，暂未参与计算（momentum 严格按基线
  的严格大小比较，不加死区）。

## 测试

```
$env:PYTHONPATH='C:\Users\投资部\Documents\deepseek-harness\default-workspace\_deps'
& '<python>' -m pytest tests -q
```

- `tests/test_engine_parity.py` 与 `vendor/tdx_quant/` 逐字段对拍，差异必须为 0；
- `tests/test_engine_properties.py` 守截断不变性、翻转当根同时同侧、8 类全覆盖；
- `tests/test_strength.py` 守段统计字段、ratio、无方向/单段边界与 spec 覆盖。
