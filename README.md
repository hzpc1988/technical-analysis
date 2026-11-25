# 技术面分析与选股技能（TAS）

> 分型 / 笔 / 段 / 势 · 9 组均线组 · 方向 · 8 类区间 · 离差 · 段级力度比较 · 背离（甲方公式基准 · 双向） · 均线多头（甲方 JX 条件） · 声明式选股示例。
>
> 口径来源：交付包《分型笔段势-均线组-方向-力度》（v10，逐字保留）+ 甲方提供的背离公式；
> 本技能在其上做**架构化**：计算内核口径零漂移，力度比较与背离逐行对齐甲方公式，
> 选股为早期示例（待甲方选股要求迭代），并为基本面 / 基金指数 / 资金面预留正式接口。
>
> **只做指标计算、读数、排序与筛选；不预测收益，不构成投资建议。**

---

## 一、特性

- **口径可信**：计算内核与交付包 v10 逐字段对拍（差异 0）；三路互证（主实现 / 公式直译 / 精确有理数）；
- **力度可迭代**：段级无量纲力度 `POWER = |MEAN_DEV| / |S_end|`，同向/反向段比较、状态分档、
  动量与标记；阈值全部在 `spec/strength/default.json`，改规格不改代码；
- **选股可迭代**：股票池 / 过滤 / 权重 / TopN 都在 `spec/selection/*.json`；改要求 = 改 JSON + 升 `spec_version`；
- **单文件报告**：内联 CSS、无外链、可离线打开、可归档；降级/合成数据强制横幅；
- **可扩展**：维度 / 因子 / 选股规则 / 报告段落四类插件注册表 + 五类数据供应方协议；
  基本面 / 基金指数 / 资金面是**已冻结的 planned 占位**（返回 `unsupported`，不产出假数据）；
- **可复现**：运行清单记录代码指纹、数据指纹、契约/规格/维度版本与降级项；
- **零重依赖**：默认腾讯行情用纯标准库；numpy + pandas 之外不强制安装。

## 二、安装

```bash
python -m pip install -e .
```

要求 Python ≥ 3.10；依赖 numpy / pandas。可选：`.[akshare]`（备用数据源）、`.[yaml]`（YAML 规格）、
`.[dev]`（pytest / pyflakes）。

## 三、快速开始

```bash
# 单标的分析（终端 + 可选单文件报告）
python analyze.py 600519
python analyze.py 茅台                        # 常用中文名：内置别名，离线可用
python analyze.py 600519 --html reports/600519.html
python analyze.py sh000300 --group-set 第2组

# 批量读数
python scan.py 600519 000001 600036

# 选股（基线规格，示例池）
python screen.py
python screen.py --out reports/screen_demo --html reports/screen_demo/report.html

# 统一入口 / 元命令
python -m tas analyze 600519
python -m tas dimensions      # 维度注册表（含 planned 路线图）
python -m tas providers       # 数据能力与供应方
python -m tas spec spec/selection/technical_baseline.json --json
python -m tas selftest        # 离线自检（注册表 + 合成数据全链路 + 报告）
```

通用参数：`--adjust qfq|hfq|none`、`--offline`（只用缓存）、`--synthetic`（合成数据）、
`--cache-dir`、`--workers`、`--verbose`。

**标的解析**：代码（`600519` / `sh000300` / `510300` / `AAPL`）与常用中文名/拼音简称
（`茅台` / `沪深300` / `hs300`）**本地解析**；其它中文名联网查腾讯 suggest，命中多个列候选、不猜。
`--offline` 只用代码与内置别名。

**测试临时目录**：pytest 的 `tmp_path` 在本机（Windows 沙箱）被 conftest 覆盖为仓库下
`.pytest_tmp/`（默认权限，避开 0o700 的 WinError 5），已加入 `.gitignore`。

## 四、输出

**终端摘要**（示例结构，非真实行情）：

```
贵州茅台(sh600519) · 数据截止 2026-11-13 · 均线组 第1组
方向：势向上 · 段向上 · 笔向下 · 分型向下    共振：分歧（与势同向 2/4）
力度：段 中（同向比值 1.03）· 势 强（1.28）
底背离：无（五档 1N/2N/4N/8N/16N）
证据：…
降级：无
```

**选股**输出四件套（`reports/screen_<日期>/`）：

| 文件 | 内容 |
|---|---|
| `selected.csv` | 入选明细（排名/代码/名称/分数/四层方向/力度） |
| `rejected.csv` | 淘汰明细（规则 id + 中文原因） |
| `results.json` | 完整结果（含运行清单） |
| `report.html` | 单文件 HTML 报告 |

## 五、目录

```
tas/contracts/     L0 契约：对象/能力协议/结果/清单/注册表/JSON 互操作（FROZEN）
tas/data/          L1 数据：代码识别/清洗/供应方（腾讯·本地·合成·可选 akshare）/缓存/PIT
tas/engine/        L2 内核：均线/分型笔段势/方向/离差/力度 + audit 三路互证
tas/dimensions/    L3 维度：technical（available）+ fundamental/fund/capital（planned）
tas/factors/       L4 因子：注册表 + 截面分位归一
tas/screening/     L5 选股：规格/规则/评分/管线/输出
tas/report/        L6 报告：单文件 HTML（段落注册）/ 终端摘要
tas/skill/         L7 触发词路由
spec/              声明式规格（selection / technical / strength / universe）
定义/              口径唯一权威（基础 v10 + 力度/选股 v1 草案）
tests/             离线测试金字塔
scripts/           完整性闸门 / CI
vendor/            交付包基线副本（parity 对拍用，只读）
参考/交付包/        原始交付包存档（provenance）
```

## 六、版本管理（V2：三轨五轴）

高频迭代（每天几十~几百次、多 AI 并行）下不再手工改版本号：

```bash
# 每次改完：记一个变更片段（不升版本）
python scripts/versionctl.py change --kind feat --scope versioning --note "一句话说明"
# 发布：唯一升版本入口；自动升 skill/contract/spec、写发布清单、CHANGELOG、打 tag
python scripts/versionctl.py release --note "对外说明"
# 校验 / 查看 / 对比 / 回滚
python scripts/versionctl.py verify --full
python scripts/versionctl.py status | log -n 20 | diff v1.0.0 v1.1.0
python scripts/versionctl.py restore <train> --to <目录>
```

- **五个轴**：train（发布列车，对外寻址）/ skill（SemVer）/ contract（契约）/ spec（规格）/ dimension（维度）；
- **内容寻址**：发布清单 + `versioning/objects/`（同内容只存一份）+ `restore` 原子恢复；
- **并行安全**：一变更一文件（`changes/`），发布时单写者聚合；账本是哈希链，篡改可检测；
- **无 git 也能用**；有 git（系统 git 或纯 Python dulwich）时自动 commit + tag；
- **自动化**：默认 `trigger_mode=task_end`——**一次任务收尾立即发一车**（`auto_release.py --task-end`，
  不等定时、不靠闹钟）；也可切换定时（每天 12:00/18:00，`--install-task`）或纯手动。
  失败自动回滚 + 告警文件/console/webhook 通知；`--status` 看状态、`--dry-run` 演练；
- **发布到 Gitee**：`python scripts/publish_gitee.py`（git 原子 push + 回读一致性校验；首次 `--force`；
  `--verify-only` 只校验）。只发布已发布快照，本地 reports/缓存/凭据不上传；
- **专业验证/监控**：`validate_divergence.py`（事件研究）、`cross_market_check.py`（多周期/跨市场）、
  `bench_divergence.py`（性能基准）、`divergence_alert.py`（新背离告警）；说明见 `定义/背离验证方案-v1.md`；
- 详细设计、与 iia/analysis-engine 的对照、迁移方案见 [`版本管理方案.md`](版本管理方案.md)。

## 七、测试

```bash
python -m pytest tests -q
python scripts/check_integrity.py
python -m tas selftest
```

测试全部离线、确定性；引擎测试含：三路互证、与交付包基线逐字段对拍（差异 0）、
截断不变性（无未来函数）、8 类全覆盖、力度边界；架构测试强制分层依赖与报告无外链。

## 八、扩展路线（为以后预留的接口）

| 未来功能 | 需要新增 | 核心代码是否改动 |
|---|---|---|
| 基本面分析与选股 | `FundamentalProvider` + `FundamentalDimension`（替换占位）+ 因子/规则/段落 + 规格权重 | **否** |
| 基金 / 指数分析与选股 | `FundProfileProvider` + `IndexMembersProvider` + `FundDimension` + 因子/规则/段落 | **否** |
| 资金面分析与选股 | `CapitalFlowProvider` + `CapitalDimension` + 资金因子/规则/段落 | **否** |
| 多维度组合选股 | 规格里开维度 + 权重；二期补正交化/中性化 | 否 |
| 回测/评价 | 二期接预留 `BacktestHook`，消费现有 `ScreenResult` JSON | 否（新增模块） |

详见 [`架构论证方案.md`](架构论证方案.md) §七、§十二。

## 九、文档索引

| 文件 | 说明 |
|---|---|
| [`SKILL.md`](SKILL.md) | 技能入口与触发词（DSH 技能 frontmatter） |
| [`AGENTS.md`](AGENTS.md) | AI 执行者开工须知 |
| [`架构论证方案.md`](架构论证方案.md) | **架构唯一依据** |
| [`论证过程记录.md`](论证过程记录.md) | 设计取舍与待裁定问题 |
| [`定义/分型笔段势-均线组-方向-力度.md`](定义/分型笔段势-均线组-方向-力度.md) | 基础口径（交付包 v10） |
| [`定义/力度与选股口径-v1.md`](定义/力度与选股口径-v1.md) | 力度比较口径（评分/选股为早期示例，非交付口径） |
| [`定义/背离口径-v2.md`](定义/背离口径-v2.md) | 背离口径 v2：甲方公式为基准，补偿求和/双向/可配置/事件（v1 为历史复刻记录） |
| [`定义/背离验证方案-v1.md`](定义/背离验证方案-v1.md) | 5 项专业验证：事件研究/多周期/组合/性能/告警 |
| [`定义/均线多头口径-v1.md`](定义/均线多头口径-v1.md) | 甲方 JX 条件（均线多头）的精确实现与边界 |
| [`CHANGELOG.md`](CHANGELOG.md) | 变更记录 |

## 十、边界

- 默认腾讯行情单次约 800 根日线：第 1/2 组完整；第 3 组「势」需 `1024·N` 根，数据不足会降级标注；
- 无回测、无收益评价、无买卖建议；
- 基本面 / 基金指数 / 资金面当前为 planned 占位（接口已冻结，实现待二期）。
