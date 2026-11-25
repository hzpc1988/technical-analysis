# 报告层 API（单标的）

> 仅单标的报告。

## 1. 入口

```python
from tas.report import render_report, render_text, register_builtin_sections

render_report(candidate, "reports/x.html", manifest=manifest, spec=spec, generated_at="2026-01-01T00:00:00")
render_text(candidate)
```

- `candidate` 必须是 `Candidate`（标的 + 维度结果）；
- `manifest` 为 `RunManifest`；`spec` 为技术面规格（可 None）；
- 固定 `generated_at` 时，同样输入生成字节一致。

## 2. 段落

| section_id | 标题 | 数据来源 |
|---|---|---|
| `global.header` | 页头 | 标的、数据截止、生成时间、规格、合成/降级横幅 |
| `global.verdict` | 结论摘要 | 四层方向、共振、段/势力度要点、数据截止 |
| `technical.groups` | 三组方向与力度 | `readings.groups`：第1组/默认/标准、第2组/2倍、第3组/4倍 |
| `technical.summary` | 技术面总览 | 四层方向/8 类/离差/本段/翻转/力度状态 |
| `technical.ma` | 均线读数 | 四层 F/M/S、乖离%、排列 |
| `technical.alignment` | 均线多头条件 | `readings.ma_alignment`：JX 档位/MA1/MA2/MA4/慢线参考/状态 |
| `technical.levels` | 四级方向与离差 | 逐层方向、b/c/a、DEV/SUM_DEV/MEAN_DEV、W、动量 |
| `technical.strength` | 力度比较 | 逐层 power/同向比/反向比/动量/状态/flags |
| `technical.divergence` | 力度比较 · 背离 | 底原式 + 顶镜像；档位/是否背离/离差和/前极值/状态/DEV 参考 |
| `technical.segments` | 最近 8 类区间 | 每层最近 3 段 |
| `technical.evidence` | 证据与降级 | evidence + degraded |
| `global.manifest` | 运行清单 | 版本/契约/维度版本/数据源/指纹/降级 |
| `global.disclaimer` | 口径与免责 | 口径文档、技能版本、免责 |

## 3. 硬约束

- 单文件：`<meta charset="utf-8">` + 内联 CSS，无 http(s) 外链、无 script；
- 数字格式统一 `tas.report.format`（NaN/None → —）；
- 段落渲染异常只降级该段，不整页报错；
- 不出现收益预测或买卖建议。
