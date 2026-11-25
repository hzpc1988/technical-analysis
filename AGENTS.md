# AGENTS.md —— 给 AI 执行者的开工须知

> **用途**：任何 AI（无论哪段对话、哪一天、是不是第一次接手）进入本仓库，
> **开工前先读这一页**。读完就知道：用户说一句话，你该敲哪条命令、怎么汇报。
>
> 用户不该记命令。**用户只说出标的，你就该把活干完。**

---

## 〇、先看你在哪

- **在仓库里**（能看到 `analyze.py` / `tas/`）→ 往下读；
- **不在仓库里** → 告诉用户仓库位置即可，不要自己猜别的路径；
  仓库默认在 `technical-analysis-stock-selection/`。
- **环境**：Python ≥ 3.10 + numpy + pandas。第一次用先跑一次
  `python -m tas selftest`（离线，不联网）确认链路通。

**三条不许**：

1. 不许反问「你要用哪个命令」「需要我加什么参数」——默认就是跑全套；
2. 不许要求用户自己敲 `python3` / 记参数——你替他敲；
3. 不许在回答里教用户敲命令——用户要看的是结果。

---

## 一、最高优先级：用户怎么说，你就怎么跑

| 用户这么说 | 你这么做 |
|---|---|
| 「600519」/「茅台」/「沪深300」/「AAPL」（**只有一个词、没有动词**） | `python analyze.py <那个词>` |
| 「分析/看下/跑一下 + 标的」 | `python analyze.py <标的>` |
| 「选股」「筛选」「选股器」「技术面选股」「筛一下」 | `python screen.py`（基线规格） |
| 「扫描 + 多个标的」「批量读数」 | `python scan.py <标的...>` |
| 「帮助」「怎么用」 | `python -m tas version` 或 `python -m tas --help` |
| 认不出是什么 | 打印用法，**不猜**；退出码 2 |

**附加条件 → 参数**（用户明确说了才加）：

| 用户说 | 参数 |
|---|---|
| 「生成报告/要个报告」 | `--html reports/<标的>_技术面.html` |
| 「不要联网/用缓存」 | `--offline` |
| 「先验证下流程/不动真数据」 | `--synthetic`（报告强制标注合成数据） |
| 「换个均线组/第2组」 | `--group-set 第2组` |
| 「从 2018 年开始」 | `--start 2018-01-01` |
| 「快点」 | `--workers 8`（选股时） |

---

## 二、标的怎么写（不猜）

- A 股个股：`600519` / `sh600519`（无前缀自动补 sh/sz/bj）；
- A 股指数：**必须带前缀**，如 `sh000001`；`000001` 会被当个股（平安银行）；
- ETF：`510300` / `159915`；港股：`00700` / `0700.HK`；美股：`AAPL` / `BRK.B`；全球指数：`^IXIC`；
- 中文名/拼音简称：`茅台` / `沪深300` / `hs300` —— 常用名称有**内置别名（离线可用）**；
  其它中文名会**联网**查腾讯 suggest 接口；命中多个时列候选，**不猜**。

**解析顺序**：内置别名 → 代码归一 → 联网名称查询。`--offline` 时只用前两步；
网络不可用时名称查询报错并给出代码写法。**认不出/多义**：原样告诉用户，
给出正确写法示例，不要替他挑一个——挑错了报告看着正常，用户不会怀疑。

---

## 三、跑之前（会话第一次）

```bash
python -m tas selftest        # 离线自检：注册表 + 合成数据全链路 + 报告；不联网
python -m tas dimensions      # 看维度状态（planned = 未实现的预留接口）
python -m tas providers       # 看数据能力与供应方（默认腾讯行情）
```

- 网络不通 → 先用 `--synthetic` 验证链路，再告诉用户「当前环境取不到真实行情」；
- 有缓存 → `--offline` 可以出旧数据报告（报告会写数据截止日，转述时别丢）。

---

## 四、跑完怎么向用户汇报（必须包含）

1. **四层方向**：势 / 段 / 笔 / 分型 各向上/向下/无方向；
2. **共振**：四项同向 / 分歧 / 含无方向；
3. **力度**：段与势的力度状态（极强/强/中/弱/极弱）与同向力度比（>1 表示这一段更猛）；
4. **背离**：底背离（甲方原式）+ 顶背离（镜像扩展）五档（1N/2N/4N/8N/16N），只说“是否背离”；
   口径见 `定义/背离口径-v2.md`；
5. **均线多头**：JX_32N/64N/128N/256N 是否成立（甲方 JX 条件，快/中/慢线持续多头+慢线不降），
   口径见 `定义/均线多头口径-v1.md`；
6. **数据截止日**与**降级项**：样本不足/数据降级/planned 维度，一条不瞒；
7. 报告路径（如果生成了 HTML）。

> 评分/选股是早期示例，**不属于当前交付口径**；汇报里不要主动讲“技术状态分”。
> 甲方给出选股要求之前，不扩展评分、不新增自造指标。

**禁止措辞**：「看涨/看跌」「建议买入/卖出」「目标价」「预计收益」「回测收益」。
允许措辞：「四层同向向上」「段力度弱于上一同向段」「1N/2N 出现底背离」。

选股结果汇报：股票池数 → 分析数 → 入选数；给前 5 名（代码/名称/四层方向/底背离）；
说明规格 id/版本与「基线示例、待迭代」；给四件套路径（selected.csv / report.html）。
（评分/选股属早期示例，非交付口径；汇报不要用“技术状态分”当卖点。）

---

## 五、改代码的规矩（要动手的 AI 看）

| 规矩 | 原因 |
|---|---|
| 基础口径只服从 `定义/分型笔段势-均线组-方向-力度.md` | 那是交付包 v10 验证过的；改公式 = 全量重审 |
| 力度/评分/选股阈值只改 `spec/**.json` | 甲方迭代要求就是改这里；改完升 `spec_version` |
| 改公式必须：升维度 version + 改口径文档 + 重跑三路互证/parity | 否则历史报告不可比 |
| 任何内容改动都要同步 `CHANGELOG.md`；发布前跑完整性闸门 | `python scripts/check_integrity.py` |
| 不许自造口径/自造校验项 | 只做方案与口径文档里写过的事；**背离只按甲方公式，评分/选股属早期示例** |
| 测试全部离线、确定性；不许在测试里联网 | 腾讯接口会变，测试不能依赖网络 |
| 分层依赖只能向下（见架构方案 §三.3） | `tests/test_architecture.py` 会拦向上 import |

### 版本怎么改（V2 起）

**不要手改版本号**：任何改动先用 `versionctl change` 记片段，发布时 `versionctl release` 自动升
skill/contract/spec 版本并同步全部载体。详见 §七 与 `版本管理方案.md`。

---

## 六、扩展：以后接基本面 / 基金指数 / 资金面（别改核心）

1. 先读 `架构论证方案.md` §七（维度插件）与 §十二（路线图）；
2. 数据：实现 `tas/contracts/capabilities.py` 里对应 `*Provider` 协议，注册进 `ProviderHub`；
3. 维度：把 `tas/dimensions/{fundamental,fund,capital}.py` 的 planned 占位替换为真实实现
   （或在第三方包用 entry point `tas.dimensions` 注册）；
4. 选股：`spec/selection/*.json` 里 `enabled=true` + 给权重，管线无需改；
5. 报告：注册 `tas.report.sections` / entry point `tas.report_sections` 的段落渲染器；
6. 测试 + 版本 + 文档；逐个维度验收。

**验收标准**：不改 `engine/`、`screening/pipeline.py`、`report/html.py`、`cli.py` 的核心分支。

---

## 七、版本管理（每次改动必做，V2 起）

```text
改完东西：python scripts/versionctl.py change --kind <类型> --note "一句话"
           （类型：feat/fix/docs/spec/refactor/perf/contract/breaking/test/chore）
看状态：  python scripts/versionctl.py status
自检：    python scripts/versionctl.py verify
发布：    python scripts/versionctl.py release --note "对外说明"   （唯一升版本号的入口）
回滚：    python scripts/versionctl.py restore <train> --to <目录>
账本：    python scripts/versionctl.py log -n 30
```

**自动化（V1.2 起）**：

```text
定时发车：python scripts/auto_release.py          # 定时任务到点执行；按配置决策
任务收尾：python scripts/auto_release.py --task-end   # 本次任务有改动就立即发车（不靠闹钟，推荐 AI 收尾用）
看会不会发：python scripts/auto_release.py --dry-run
看状态：  python scripts/auto_release.py --status
装任务：  python scripts/auto_release.py --install-task   # 每天 12:00/18:00（可配）
失败时：自动回滚 + 告警文件 + console + 可选 webhook（环境变量 TAS_RELEASE_WEBHOOK）
发布到 Gitee：python scripts/publish_gitee.py             # 推送+回读校验（首次 --force）
只校验云端：  python scripts/publish_gitee.py --verify-only
事件研究：    python scripts/validate_divergence.py --symbols 600519 sh000001
多周期检查：  python scripts/cross_market_check.py --symbols 600519 --frames 1,4,16
性能基准：    python scripts/bench_divergence.py
背离告警：    python scripts/divergence_alert.py --symbols 600519 --notify
```

**什么算“一次任务收尾”（必须同时满足 4 条）**：

1. 用户本次请求的目标已完成（功能/修复/文档/分析）；
2. 自测已过（相关测试，或至少 `versionctl verify`）；
3. 没有“改到一半”的中间态（文件已保存、临时文件已清理）；
4. 即将向用户汇报 / 交给下一环节。

**收尾固定动作（AI 必须执行，用户说“先别发”除外）**：

```text
python scripts/versionctl.py verify
python scripts/auto_release.py --task-end     # 有改动就升一版；无改动自动跳过
```

> 不执行会怎样：工作区仍是新代码，但对外/交接仍是旧版本——`status` 会显示“未发布文件差异”，
> 下次任务收尾必须补发。忘记时可选定时任务兜底（`--install-task` / `--watch` 二期）。

**纪律**：

1. **不许手工改版本号**（`VERSION` / `tas/version.py` / `pyproject.toml` / `SKILL.md`）；
   版本只由 `release` 或 `auto_release` 写；
2. 一次改动一个片段，别攒；片段是并行 AI 的“无冲突记录面”；
3. 发布必须过门禁（tests + integrity）；正式发布不许 `--skip-gates`；
4. 不要手改 `versioning/**`、`changes/**` 已归档内容——`verify` 会发现；
5. 详细机制/迁移/对照见 `版本管理方案.md`（§十一 自动化）。

---

## 八、快速对照表

```text
用户说一个标的                    → python analyze.py <标的>
用户要报告                        → python analyze.py <标的> --html reports/xxx.html
用户说「选股/筛选」                → python screen.py
用户说「扫描 600519 000001」       → python scan.py 600519 000001
用户说「不要联网」                → 加 --offline
用户说「先验证流程」              → 加 --synthetic
第一次开场                        → python -m tas selftest
不知道有哪些维度/接口              → python -m tas dimensions
不知道数据从哪来                  → python -m tas providers
改规格前先看                      → python -m tas spec spec/selection/technical_baseline.json
改完一次迭代                      → python scripts/versionctl.py change --kind ... --note "..."
提交/发布前                       → python scripts/versionctl.py verify
正式发布                          → python scripts/versionctl.py release --note "..."
```

---

## 九、数据与降级纪律（重要）

| 场景 | 正确做法 | 错误做法 |
|---|---|---|
| 网络失败 | 报中文原因；建议 `--offline` / `--synthetic` | 静默返回空结果 |
| 样本不足（新股/新指数） | 维度标 `degraded`，报告显示「样本不足」 | 照样给方向与分数，不吭声 |
| 第3组「势」数据不足 | 说明需要 1024 根、当前数据窗口不够 | 用第1组结果冒充第3组 |
| planned 维度（基本面等） | 明确说「尚未实现，不参与评分」 | 说「基本面分析已支持」 |
| 合成数据 | 顶部横幅 + 汇报里说明 | 当成真实行情汇报 |
