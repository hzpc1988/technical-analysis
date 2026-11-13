# 选股管线（tas/screening）

> 实现契约见 `tas/screening/API.md`；本文件记录**落地口径与偏差**，评审时先看这里。

## 1. 分层与依赖

- `spec.py`：声明式规格 → 冻结数据类（`SelectionSpec` 等）+ 严格校验 + `describe_spec`；
- `rules.py`：硬过滤规则协议与 6 条内置规则，只读 `Candidate.meta/dimensions`；
- `scoring.py`：维度覆盖、因子截面分位、综合分、可复现排序；
- `pipeline.py`：取数 → 维度分析 → 过滤 → 评分 → 选择 → 运行清单；
- `outputs.py`：固定四件套 `selected.csv` / `rejected.csv` / `results.json` / `summary.md`。

依赖只向下：contracts / dimensions.base / factors；**不 import engine / report**；
选股池默认 `tas.data.universe.load_universe` 走函数内延迟 import，可传 `universe_loader` 注入。
注册表（维度/因子/规则）默认取 `tas.registry` 全局实例，均可注入局部 `Registry` 做离线测试。

## 2. 规格

- 三份规格各司其职：`spec/selection/*.json`（总规格）、`spec/technical/*.json`（维度参数）、
  `spec/strength/*.json`（力度阈值）；相对路径一律相对仓库根解析。
- 维度规格的 `params` 作为 `DimensionSpec.config`，其中 `strength_spec` 路径**内联**为
  `load_strength_spec()` 的返回 dict（含 `params` 与 `spec_version`）。
- 校验错误一律 `SpecError`，中文信息带“文件 + 字段路径”，例如：
  `规格文件 spec/selection/x.json 字段 scoring.dimension_weights.foo：维度 'foo' 未在 dimensions 中声明`。
- `spec_version > SPEC_API_VERSION`、未知键、未知维度/规则/因子、非法权重、非法
  `top_n` / `min_bars` / `min_dimension_coverage` 都会被拒绝。
- **planned 维度**：`enabled=true` 允许加载；`load_selection_spec(..., dimensions=注册表)` 会写
  `spec.warnings`，`run_screening` 校验阶段还会再算一次并写入 `ScreenResult.degraded`
  （去重保序），运行时跳过该维度、不产出假数据。

## 3. 评分公式（最终实现）

```
coverage = Σ w_d(该候选项有维度分) / Σ w_d(规格启用维度)
coverage < min_dimension_coverage → 不评分，rejected_by += ["scoring.coverage"]

score = (Σ_d w_d·score_d + Σ_f w_f·100·p_f) / (Σ_d w_d + Σ_f w_f)
```

- `score_d` 为维度分（0–100，越界夹取）；`p_f` 为因子截面分位（0–1）。
- **与 API.md 的唯一口径偏差**：分母只累计“本次真正有值的分项”，即缺失的维度分/因子分
  按权重**重归一**（与 `tas.dimensions.base.weighted_score` 的既有约定一致），而不是固定
  分母惩罚缺数据；全部分项缺失 → `score=None`（`_select` 阶段记
  `scoring.no_components` 并进 rejected 明细）。
- 因子只有在 `scoring.factor_weights` 显式列出且已注册时才参与；`DimensionResult.factors`
  自带原值只作报告证据，评分层不自动加权。
- 排序：score 降序、`None` 最后，并列按 `instrument.key` 升序；`candidate.factors`
  写回**截面分位 0–1**（key = 因子 id）。

## 4. 管线行为

- 取数：`hub.get_bars` 逐标的；若 hub 提供 `fetch_many` 则优先使用；并发默认
  `spec.data.workers`。单标的取数失败 → `rejected_by=["data.error"]`，并写
  `ScreenResult.degraded` 的 `data.error: <key> <原因>`，**不中断整批**。
- 维度：按规格启用顺序分析；能力缺失 → `unsupported`；抛异常 → `DimensionStatus.ERROR`
  + `degraded`（不拖垮整批）；planned 维度跳过并在候选 `meta.dimension_status` 记
  `unsupported`。
- 硬过滤：按 specs 顺序执行，第一个失败即记录中文原因（`meta.filter_reasons` + rejected 明细）。
- 选择：Top N 与 `min_score`；未入选记 `select.top_n` / `select.min_score`。
- 汇总：`ScreenResult` + 完整 `RunManifest`（`code_fingerprint` 用
  `tas.contracts.code_fingerprint`；`data_fingerprint` = 候选 `key/last_date/bars` 的
  `sha256_json`；数据源、能力、维度/因子/规则版本、降级项都入清单）。
  `run_id` 由 `now` + 规格标识确定性生成——同一 `now` 两次运行 `results.json` 字节一致。

## 5. 输出（文件名固定）

| 文件 | 内容 |
|---|---|
| `selected.csv` | utf-8-sig；symbol/name/market/score/rank/四层方向/四层力度/resonance/flags/last_date |
| `rejected.csv` | utf-8-sig；symbol/name/rule_id/reason（中文原因） |
| `results.json` | 完整 `ScreenResult.as_dict()`（跨技能 JSON 契约） |
| `summary.md` | 运行参数、样本统计、Top N、拒绝原因分布、降级项、免责声明 |

## 6. 测试

`tests/test_spec.py` / `test_rules.py` / `test_scoring.py` / `test_pipeline.py` / `test_outputs.py`：
规格样例与错误、规则边界、权重/覆盖/分位/并列排序、伪造 hub + 伪造维度全链路（含单标的
失败隔离、planned 跳过、determinism）、四件套格式。全部离线、确定性，注册表一律用局部实例。
