---
name: technical-analysis-stock-selection
description: >-
  技术面分析与选股（分型/笔/段/势 · 9 组均线组 · 方向 · 8 类区间 · 离差 · 段级力度比较 · 底背离）。
  用户在对话框里发出**任何单独的股票/ETF/指数代码或名称**（如「600519」「茅台」「沪深300」「AAPL」，
  哪怕只有一个词、没有任何动词）一律视为「对该标的技术面分析并出报告」，直接开跑；
  不要反问要什么，不要只复述行情，不要问怎么取数。
  用户说「选股」「筛选」「选股器」「技术面选股」「筛一下」→ 跑技术面选股管线（示例规格，可迭代）。
  用户说「扫描」+ 多个标的 → 批量读数表。
  输出：四层方向、均线读数、8 类区间、离差、力度比较、背离（底原式+顶镜像）、均线多头（JX）；单文件 HTML 报告 + CSV/JSON。
  力度阈值与选股规则是基线草案，按甲方要求逐期迭代——改 spec 不改代码。
version: 1.8.0
---

# 技术面分析与选股技能（TAS）

**一句话**：输入「600519」，得到分型/笔/段/势四层方向、均线读数、8 类区间、
离差与段级力度比较，外加一份可离线打开的单文件 HTML 报告；说「选股」则跑声明式选股管线。

> 只做**指标计算、读数、排序与筛选**；不预测收益，不构成投资建议。
> 基础口径唯一权威：`定义/分型笔段势-均线组-方向-力度.md`（交付包 v10，逐字保留）；
> 力度与背离的新增口径：`定义/力度与选股口径-v1.md`、`定义/背离口径-v2.md`；
> 评分/选股为早期示例，非交付口径。

## 触发词（与 `tas/skill/triggers.py` 同步，`tests/test_triggers.py` 校验）

| 用户说 | 执行 |
|---|---|
| `选股` / `筛选` / `筛选股票` / `选股器` / `技术面选股` / `选股分析` / `帮我选股` / `筛一下` | 跑选股管线：`python screen.py` |
| `扫描` / `批量读数` / `看一批` / `扫一下` + 多个标的 | 批量读数表：`python scan.py <标的...>` |
| `分析` / `技术面分析` / `看一下` / `看下` / `跑一下` / `跑` + 标的 | 单标的分析：`python analyze.py <标的>` |
| 直接给标的（代码/中文名/拼音简称/`^IXIC` 等） | 单标的分析：`python analyze.py <标的>` |
| `帮助` / `help` / `用法` | 打印用法 |

**三条不许**（沿用既有技能项目验证过的纪律）：

1. 不许反问「你要哪个命令/怎么取数」——先跑默认入口；
2. 不许猜标的：认不出/多义就报错并给出正确写法，不硬套一个分析；
3. 不许在回答里只丢一个报告路径——必须把四层方向、力度状态、降级项说清楚。

## 快速开始

```bash
# 方式一：直接分析（Windows 命令提示符/ PowerShell 均可）
python analyze.py 600519                    # 终端读数
python analyze.py 茅台                      # 常用中文名（内置别名，离线可用）
python analyze.py 600519 --html report.html # 同时生成单文件 HTML
python analyze.py 600519 000001 600036      # 多标的

# 方式二：统一入口
python -m tas analyze 600519
python -m tas screen                        # 选股（基线规格）
python -m tas scan 600519 000001            # 批量读数
python -m tas dimensions                    # 看维度注册表（含 planned 路线图）
python -m tas providers                     # 看数据能力与供应方
python -m tas selftest                      # 离线自检（不联网）
```

**标的写法**：代码（`600519`/`sh000300`/`510300`/`AAPL`）与常用中文名/拼音简称
（`茅台`/`沪深300`/`hs300`）优先**本地解析**；其它中文名联网查腾讯 suggest 接口，
命中多个时**列候选**、不猜；`--offline` 时只用代码与内置别名。

**依赖**：Python ≥ 3.10 + numpy + pandas（`pip install -e .`）。
默认行情走腾讯公开接口（纯标准库，无需 token）；`--offline` 只用本地缓存；
`--synthetic` 用合成数据验证链路（报告会强制标注「合成数据」）。

## 目录与架构（详见 `架构论证方案.md`）

| 层 | 目录 | 职责 |
|---|---|---|
| L0 契约 | `tas/contracts/` | 对象、能力协议、结果、清单、JSON 互操作（FROZEN） |
| L1 数据 | `tas/data/` | 代码识别、清洗、多供应方回退、PIT 缓存 |
| L2 内核 | `tas/engine/` | 均线、分型/笔/段/势、方向、离差、力度；`audit/` 三路互证 |
| L3 维度 | `tas/dimensions/` | 技术面（available）；基本面/基金指数/资金面（planned 占位） |
| L4 因子 | `tas/factors/` | 可注册因子与截面分位归一 |
| L5 选股 | `tas/screening/` | 声明式规格 → 过滤 → 评分 → 排序 → 四件套输出 |
| L6 报告 | `tas/report/` | 单文件 HTML（段落可注册）、终端摘要 |
| L7 接口 | `tas/cli.py`、`tas/skill/triggers.py` | 命令与触发词路由 |

**扩展接口**（以后接基本面 / 基金指数 / 资金面，核心代码不改）：

- 数据能力：`tas/contracts/capabilities.py`（`Capability` + `*Provider` 协议 + 未来快照契约）；
- 分析维度：`tas/dimensions/base.py`（`AnalysisDimension` 协议；内置 + entry point 发现）；
- 因子/规则/报告段落：`tas/registry.py`（`FACTORS` / `RULES` / `REPORT_SECTIONS`）；
- 选股规格：`spec/selection/*.json`（股票池/过滤/权重/TopN，改规格不改代码）。

## 版本管理（AI 必读，V2 起）

- **迭代**：改完任何代码/规格/文档后，跑
  `python scripts/versionctl.py change --kind <feat|fix|docs|spec|breaking|test|chore> --note "说明"`；
  **不要手工改版本号**（`VERSION`/`version.py`/`pyproject.toml`/`SKILL.md` 四处）。
- **发布**：`python scripts/versionctl.py release --note "对外说明"`——聚合变更片段、自动升
  skill/contract/spec 版本、生成不可变发布清单（内容寻址）、自动写 CHANGELOG、打 git tag（可用时）。
- **校验**：`python scripts/versionctl.py verify [--full]`；**回滚**：`restore <train> --to <目录>`。
- **自动化**：默认“任务收尾即发”——任务结束时跑 `python scripts/auto_release.py --task-end`
  （有改动就立即发一车，不等定时、不靠闹钟；无改动自动跳过）；失败自动回滚并通知。
  “任务收尾”= 本次请求完成 + 自测通过 + 无中间态 + 准备汇报，四者同时满足；用户说“先别发”除外。
  也可用定时模式（`--install-task` 注册每日两班）、`--status` 看状态、`--dry-run` 演练。
- **发布到 Gitee**：`python scripts/publish_gitee.py`（原子 push + 回读一致性校验；首次 `--force`；
  只校验用 `--verify-only`）。只发布已发布快照，本地 reports/缓存/凭据不上传。
- **专业验证/监控**：`python scripts/validate_divergence.py`（事件研究）、`cross_market_check.py`（多周期）、
  `bench_divergence.py`（性能）、`divergence_alert.py`（新背离告警）；方法见 `定义/背离验证方案-v1.md`。
- 机制与对照（为什么比整数版本/计数器版本更耐高频迭代）：见 `版本管理方案.md`；
  版本策略只在 `versioning.json` 改。

## 口径纪律（摘要，完整见 `定义/` 两份文档）

1. **均线组**：9 组（1N…256N），同周期取 3 组分型笔段势（1/4/16/64、2/8/32/128、4/16/64/256）；
2. **方向**：`F>S 且 M>S` → 向上；`F<S 且 M<S` → 向下；其余沿用上一根；判等留 `1e-9` 相对容差；
3. **8 类**：6 种排列 × 方向；`F>S>M`、`M>S>F` 分居两侧沿用上一根；
4. **离差**：`DEV = MAX(F,M)−S`（向上）/`MIN(F,M)−S`（向下），`SUM_DEV` 自翻转起累加，
   `MEAN_DEV = SUM_DEV / W`，`W` = 本段根数（含翻转当根）；
5. **力度（v1 草案）**：`POWER = |MEAN_DEV| / |S_end|`；段级比较同向/反向段；
   阈值在 `spec/strength/default.json`，**不是已验证的最优参数**；
6. **背离（甲方公式基准，v2）**：底背离逐行对应甲方通达信公式；顶背离按镜像对称扩展；
   补偿求和 + NaN 掩码 + O(n) 窗口 + 事件/质量标记；口径见 `定义/背离口径-v2.md`。
7. **均线多头（甲方 JX 条件）**：32N/64N/128N/256N 的快/中/慢线持续多头 + 慢线不降；
   用显式区间状态机替代 `EVERY/BARSLAST` 的模糊边界；口径见 `定义/均线多头口径-v1.md`。
   评分/选股是早期示例，不属于当前交付口径，等甲方选股要求后再重做或删除。

## 能力边界（真假表，不含糊）

| 说法 | 真假 | 说明 |
|---|---|---|
| 给代码/名称能出技术面报告 | ✅ 真 | 代码与常用别名本地解析；其它中文名联网查腾讯 suggest，多义列候选 |
| 无网络也能跑通全链路 | ✅ 真（合成数据） | `--synthetic`，报告顶部强制「合成数据」横幅 |
| 断网也能出旧数据报告 | ✅ 真 | `--offline` 用缓存，报告写数据截止日 |
| 能选股 | ✅ 真（基线规格） | 规格在 `spec/selection/technical_baseline.json`，规则/权重待甲方迭代 |
| 能回测收益 | ❌ 假 | 本期不做，接口预留（`BacktestHook`） |
| 基本面/资金面/基金选股 | ❌ 假（planned） | 接口已冻结，维度返回 `unsupported`，不产出假数据 |
| 第3组「势」需要 1024 根日线 | ⚠️ 边界 | 默认腾讯单次约 800 根；第1/2组完整，数据不足会降级标注 |
| 评分高 = 会涨 | ❌ 假 | 评分只描述技术状态；不构成投资建议 |

## 交付物与迭代

- 单标的分析：终端摘要 + `--html` 单文件报告 + `--json` 结果；
- 选股：`reports/screen_<日期>/` 下 `selected.csv` / `rejected.csv` / `results.json` / `report.html`；
- **力度比较与选股要求的迭代入口**：
  - 只改阈值/权重/股票池/TopN → 改 `spec/**.json`，升 `spec_version`，不改代码；
  - 新增规则/因子/维度 → 走注册表（见 `架构论证方案.md` §七、§十二）；
  - 改公式 → 必须升维度版本 + 口径文档 + 重跑三路互证。

## 文档

| 文件 | 用途 |
|---|---|
| `AGENTS.md` | AI 执行者开工须知（用户说一句话 → 该敲哪条命令、怎么汇报） |
| `架构论证方案.md` | **架构唯一依据**：七层、契约、扩展点、路线图、治理 |
| `论证过程记录.md` | 设计取舍与待裁定问题 |
| `定义/力度与选股口径-v1.md` | 力度比较口径（评分/选股为早期示例，非交付口径） |
| `定义/背离口径-v2.md` | 甲方公式为基准的背离口径（精准/通用/实用；v1 为历史复刻记录） |
| `定义/均线多头口径-v1.md` | 甲方 JX 条件（均线多头）的精确实现、边界与测试 |
| `.ta-skill.json` | 给任何 AI 的一屏入口说明 |
| `README.md` | 安装、命令、测试、目录 |
