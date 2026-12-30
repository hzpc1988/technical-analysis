# 财务和技术条件选股SKILL方案

版本：以仓库根 `VERSION` 为唯一来源（发布工具自动写入）｜状态：现役｜负责人：technical-analysis 维护者

> **先说清楚**：想从 A 股里先用扣非财务条件筛出少数候选，再看它们是否满足六组技术条件，直接说「选股」。你会拿到 `reports/realtime/` 下的 HTML 主报告、CSV 明细和完整 JSON。先看**数据日期、命中组、数据不足和错误**；结果只说明条件是否成立，不预测收益，也不是买卖建议。关键限制：**单说「选股」不会替你刷新通达信日线或重跑财务筛选**，必须先更新数据并按顺序运行。最新正式验证：2026-12-30 本地真实选股，财务候选 345 只、报价/分析 345 只、命中 22 只、数据不足 0、错误 0；发布前全量测试和完整性门禁通过。

## 1. 能做什么、什么时候别用

这个技能服务的是“用可解释、可复核的本地数据做条件筛选”的人：先在全市场做财务约束，减少技术计算量，再在候选里算六组技术条件。它只报“满足 / 不满足 / 缺什么”，不替人做交易决定。

| 你想做什么 | 它会做什么 | 你会拿到什么 |
|---|---|---|
| 按财务条件和技术条件选股 | 读财务候选，拉最新腾讯报价，用本地通达信前复权日线算六组条件 | `reports/realtime/` 的 HTML、CSV、`realtime_scan.json`、`current_full.json`、`meta.json` |
| 只重算财务候选 | 对全市场跑 CWTJ，生成下一轮技术扫描的股票池 | `reports/fin_screen_all/financial_candidates.json`、`candidates.txt` |
| 没有本地通达信目录时找技术候选 | 自动转到外部源路径，使用东财财务、腾讯/回退 Baostock 长历史 | `reports/cloud_real/` 的 JSON 和 HTML；**当前云端财务卡片有已知问题，见第 5 节 U2** |
| 看一只股票的技术面（同一仓库的另一条功能） | 按均线组方向、力度、背离、均线多空给读数 | 终端摘要；加 `--html` / `--json` 才另存文件。它不跑 CWTJ，也不是本方案的选股报告 |

- **适合**：做 A 股条件筛选、能先更新通达信本地数据、看得懂“命中不等于会涨”的人。
- **不适合**：预测涨跌或选买卖点；做审计或公告原文鉴证；需要港股/美股/指数/基金估值筛选；拿一份旧报告当当前行情。单只股票深度分析不是本方案，本仓库只提供技术面读数。
- **不承诺**：不保证收益，不保证命中股质量，不保证财务包覆盖所有上市股票；数据缺失不补 0、不编造、不把“没算到”说成“通过”。程序不验证行情是否最新，**新鲜度由使用前的人/上游负责**。
- **状态和负责人**：现役，由 technical-analysis 维护者维护。

## 2. 怎么说、拿什么

| 你说/输入 | 实际入口 | 你会拿到 |
|---|---|---|
| 「选股」「条件选股」「财务与技术选股」等 | 本地通达信两个行情目录都存在时：`python analyze.py 选股` → `scripts/realtime_scan.py` | `reports/realtime/` 五件套：HTML、CSV、`realtime_scan.json`、`current_full.json`、`meta.json` |
| 先更新财务候选（必要前置，不是选股触发词） | `python scripts/tdx_financial_screen_all.py` | `reports/fin_screen_all/candidates.txt`、`financial_candidates.json` |
| 本地没有通达信行情目录时仍说「选股」 | 自动转到 `scripts/cloud_select.py --out-dir reports/cloud_real --workers 4` | `reports/cloud_real/` 的 `current_full.json`、`meta.json`、`cloud_scan.json`、HTML；**没有 CSV** |
| 「600519」「看下贵州茅台」等 | 本仓库单股分析的 `python analyze.py 600519` | 终端技术面摘要；可选 `--html`、`--json` |

8 个选股触发词是：`选股、选股票、筛选股票、挑选股票、条件选股、财务选股、技术选股、财务与技术选股`；完整清单见 `SKILL.md` 和 `tas/skill/triggers.py`。`analyze.py` 只按这 8 个首词精确分到选股；其他自然语言（如“分析”“帮助”）由上层 DSH 技能或 `python -m tas` 的完整路由处理，`analyze.py` 不剥这些词。认不出就不猜，按用法提示或报错。

**可以直接照做的例子（本地标准链路）：**

```powershell
cd technical-analysis
python scripts/tdx_financial_screen_all.py --cache reports/tdx_financial_cache --out-dir reports/fin_screen_all
python analyze.py 选股
```

- 必填：选股本身无必填参数；但要先有通达信本地行情和正确报告期的财务数据，并已有 `candidates.txt`。
- 默认：TDX 根目录 `D:\app\new_tdx64`；候选 `reports/fin_screen_all/candidates.txt`；输出 `reports/realtime`；只跑一次（`--interval 0`）。财务筛选默认 `--source auto`、TDX 缓存和输出 `reports/fin_screen_all`。
- 可选：`realtime_scan.py` 可用 `--tdx-root`、`--symbols-file`、`--out-dir`、`--interval`；`--interval` 为正时成功后循环，至少间隔 5 秒。
- 运行前提：Python 依赖可自动补到项目运行时；通达信 `vipdoc` 日线和 `gbbq` 已更新；财务缓存覆盖当前报告期；能访问腾讯报价；工作区可写。财务筛选通常几秒，345 只候选扫描通常一两分钟，视磁盘/网络而定。
- 怎样算成功：命令退出码 0，`reports/realtime/` 出现本次 `generated_at` 对应的五件套，HTML 与 `current_full.json` 的股票数相等且等于 `hit_count`；**零命中也是成功报告（空结果）**，不是失败。

> **环境路由的重要前提**：程序只看 `vipdoc/sh/lday` 和 `vipdoc/sz/lday` 两个目录是否存在，不看日线日期、数量或内容。目录存在但日线过期时会走本地链路并可能给出失真命中；必须先人工更新通达信数据。`realtime_scan.py` 的默认 TDX 根目录不读取 `TAS_TDX_ROOT`，自定义根目录时请直接运行脚本并传入同一 `--tdx-root`。

## 3. 结果怎么读

| 你看到的状态 | 意思 | 你下一步做什么 |
|---|---|---|
| `hits` / `hit_count` | 财务条件 CWTJ 通过，且技术上至少一组命中 | 看命中组、数据日期和完整技术文字；不等于收益判断 |
| `data_insufficient` | **很窄的**数据不足：势上段下组的基础、背离、额外条件已真但缺锚/参考段；势上段上组的基础、情形已真但缺锚/参考段等，原因以 `missing` 开头 | 看具体 `reason`；可以补长历史缓存后重跑。它**不是所有算不出来或未命中的总数** |
| `errors` | 该股票没有本地日线、没有实时报价、日线不足 256 根，或解析/复权/求值异常 | 补对应数据/权限后重跑；不要把它当“不满足” |
| `meta.status = ok` | 无错误且至少一条命中 | 按正常报告阅读 |
| `meta.status = empty` | 无错误但零命中；报告仍有效 | 接受空结果，不是程序失败 |
| `meta.status = unknown` | 有错误、但仍有命中；报告只部分可信 | 逐条看 `errors`，别把覆盖不全当全覆盖 |
| `meta.status = failed` | 有错误且没有任何命中 | 先修复数据/运行错误再重跑 |
| CSV 的「数据状态」 | 目前代码把 `restated` / `missing` 证据格显示为「巨潮原值支持TDX（东财重述）」；其余（包括 `diff`、`no_target` 或无证据记录）显示「TDX/东财全期一致」 | **当前标签有已知误标，不能当作可靠核验结论，见第 5 节 U1** |

- **数据日期与报告日期**：先看 `as_of`（成功行里最大的 `data_last_date`）和 `generated_at`（生成时间，东八区）。`as_of` 不是统一的交易日，也不证明日线中间没有缺口；报告文件名里的日期来自 `as_of`，文件时间来自生成时刻。
- **组名**：`势上段下组` 指原有三组（第1/2/3组）；`势上段上组` 是“势上段上向下笔组”的简称，报告和 CSV 里的短标签为“势上段上·1/2/3组”。
- **版本**：根目录 `VERSION`、`tas/version.py`、报告 `meta.build_id`；版本由版本工具写入，不在本文多处手抄。
- **不能从结果推出**：未来涨跌或收益；买卖点；公司已审计或公告原文已核实；“TDX/东财全期一致”是独立双源确认（两者可能同源，且当前标签有误标）；零命中等于没风险；数据日期新等于连续交易日完整。
- **一个真实实例**：2026-12-30 22:54:52，本地链路（当时代码 v2.30.11）财务代码并集 5,581 → 财务候选 345 → 报价/分析 345 → 命中 22、数据不足 0、错误 0；命中：势上段下·3组 16、势上段下·2组 2、势上段上·3组 4。报告位于 `reports/realtime/基础财务条件与技术条件选股_22只_2026-12-30.html`。这是带日期的历史样例，后续数值会随行情变化。

## 4. 出错怎么办、安全边界

**前提和副作用**：选股要读本地通达信日线、除权文件和财务缓存，要联网请求腾讯报价，会写 `reports/realtime/.realtime.staging-*`、`.realtime.backup-*` 和正式 `reports/`；不会登录证券账户、下单、撤单或改写你未指定的交易数据。本地选股不要求 Gitee 账号或令牌；只有发布/同步才用私人令牌。

| 情况 | 它怎么处理 | 你会看到什么/怎么办 |
|---|---|---|
| 通达信日线没刷新 | **不会报错**；只把最新报价追加到旧末根或替换同日后求值，中间缺口不补 | 这是最容易踩的坑。先在通达信客户端下载盘后数据，再重跑财务筛选和选股；看 `as_of` 与本地 `.day` 日期是否一致 |
| 财务缓存旧/缺/报告期不对 | 已有且大于 100KB 的财务文件直接复用，不按日期刷新；当前 `PERIODS` 固定 9 期；缺失或过小才下载；通达信加载异常且 `--source auto` 才回退东财 | 核对财务缓存报告期和 `financial_candidates.json.source`；报告期需由维护者更新 `PERIODS` 后重跑 |
| 某股无本地日线/无报价/不足 256 根 | 记入 `errors` 并跳过该股；其他股票继续 | 看 `realtime_scan.json` 的 `errors`，补齐行情或换股票池后重跑；不要手工填数 |
| 技术缺失锚点/参考段 | 不通过；只有符合窄口径的才进 `data_insufficient`，其余可能只是未命中或 false | 用 `python scripts/prefetch_long_history.py --from-scan` 补只读缓存后重跑；该列表不是全部样本不足 |
| 暂存/HTML/CSV 校验失败或替换中断 | 暂存失败不动正式报告；替换异常逐步回滚旧五件套；返回失败 | 看 stderr 的错误与 `exit code 1`；修复后重跑。不要手工把暂存文件冒充正式报告 |
| 零命中 | `meta.status=empty`，仍生成有效五件套并退出 0 | 正常接受，不要把空报告删掉或当报错；若怀疑数据问题，先核对数据日期和 errors |
| 旧 `realtime_scan.md` 被占用删不掉 | 五件套已上线后才尝试删除，失败只警告并仍返回成功 | 新报告不受影响；解锁后再次扫描或清理会重试 |
| 本地 TDX 目录缺失，自动走了云端 | 使用东财 DMSK 财务 + 外部长历史；只写四个文件（无 CSV） | 当前云端 HTML 的财务金额/期次显示有严重已知缺陷，不能拿它的财务卡片作判断；见 U2 |
| 依赖缺失 | 启动时自动安装/激活到项目运行时；失败退出 2，不写系统 Python | 看首次运行提示；网络或磁盘不足时补依赖后重试 |

**安全底线**：

- 不伪造行情、财务值或结论；缺失不补 0；不把“未命中”改写成“通过”。
- 不悄悄放宽财务或技术条件；不把 `data_insufficient` 当作通过。
- 不写证券账户、不自动交易；不把 Gitee 令牌写进 URL、报告、日志或仓库。
- 正式报告要先完整生成并校验后才替换；失败时保留旧报告。旧 MD 清理失败不推翻已上线的新报告。

## 5. 依据、验证与改版

| 内容 | 以哪份为准 |
|---|---|
| 基础技术定义（分型/笔/段/势、9 组均线、方向、力度） | `定义/分型笔段势-均线组-方向-力度.md`（交付包 v10） |
| 三个技术条件与选股分支口径 | `定义/三个技术条件口径.md`；具体布尔值/证据输出以 `tas/engine/condition.py` 实现为准 |
| 财务条件 CWTJ、固定报告期与数据单位 | `README.md`、`scripts/tdx_financial_screen_all.py`、`scripts/tdx_financial_condition.py` |
| 启动说法与入口 | `SKILL.md`、`tas/skill/triggers.py`；命令行参数以 `python analyze.py --help`、`python scripts/realtime_scan.py --help` 为准 |
| 技术实现、目录和数据说明 | 本方案附录 A、`README.md`、对应脚本；架构分层仍见同名历史代码注释与 `论证过程记录.md` |
| 历史取舍和旧发布 | `论证过程记录.md`、`CHANGELOG.md`、`versioning/releases/`；只作追溯，不替代现行口径 |
| 版本号 | 根目录 `VERSION` 与 `tas/version.py`（发布工具同步）；不在正文多处手写 |

| 对外说法/能力 | 怎么验证 | 当前结果/日期 |
|---|---|---|
| 全量离线测试通过 | `python -m pytest -q` | 2026-12-16 全量 pytest 退出 0；2026-12-30 文档发版前门禁再次运行 `tests`、`integrity` 均通过 |
| 真实本地选股能出报告 | `python scripts/tdx_financial_screen_all.py` 后 `python analyze.py 选股` | 2026-12-30 22:54:52：财务候选 345，报价/分析 345，命中 22，数据不足 0，错误 0；HTML/CSV 22 行同序 |
| 报告和本地版本一致 | `python scripts/versionctl.py verify` | 2026-12-30 通过；版本以 `VERSION` 为准 |
| 本地残留可清到 0 | `python scripts/cleanup.py` | 2026-12-30 本地残留 0 项 |
| 文档结构和链接可落地 | `python scripts/check_docs.py`、`python scripts/check_integrity.py` | 文档检查通过；完整性检查在发版门禁中通过 |

**改版时**：改财务或技术口径须同时改权威定义、实现和回归测试，重跑全量 pytest、真实选股验收、`versionctl verify`、文档/完整性检查，再按仓库规定走 `python scripts/finalize_task.py ...` 发布；只改说明文字也要检查与代码和规则是否一致，不能把实现现状写成新口径。旧报告不重签、不冒充新版证据；需要保留就另存并标日期，当前报告重跑会替换同名五件套。

**未完成事项（2026-12-30 核对，负责人均为 technical-analysis 维护者）：**

| 编号 | 问题/影响 | 什么算解决 | 下次检查 |
|---|---|---|---|
| U1 | 报告证据状态误标：`restated`/`missing` 都显示“巨潮原值支持TDX（东财重述）”，`diff`/`no_target`/无证据却显示“TDX/东财全期一致”。2026-12-30 的 22 只中仅 1 只有证据格，其余 21 只无证据也显示一致 | 按真实状态分列，缺证据显示“未核验/无记录”，不再默认一致；补覆盖统计与测试 | 下次报告展示或证据链改动前 |
| U2 | 云端选股 HTML 财务卡片错位：原始 9 期、万元级 `ttm/single` 被套进本地 4/6 期、亿元级渲染，且 TTM 与 `g` 期次不一致 | 云端也做正确同口径转换并测试，或暂时隐藏/禁用云端财务卡片 | 下次启用云端选股或修云端报告前 |
| U3 | 本地行情新鲜度无检查；扫描最低 256 根、错误文案 300 根、HTML 页脚 1,026 根不一致；完整 JX 样本门与实时求值口径未统一 | 增加新鲜度提示/拦截，统一阈值、文案和 insufficient 判定并有测试 | 下次扫描或样本不足口径改动前 |
| U4 | 势上段上组基础限制文档写四段都在锚级别向上之后，代码按段末 `< anchor_start` 拒绝，锚前开始但锚后结束的段仍可被引用 | 明确最终口径并让定义、代码和测试一致 | 下次技术条件口径改动前 |
| U5 | 云端分支无 CSV、无整组暂存/回滚，JSON 与 HTML 排序不同；TDX 自定义根目录的环境判断与 `realtime_scan` 默认值不一致 | 补齐云端产物一致性，或明确标注为“仅技术候选参考”；修正根目录路由并测试 | 下次云端分支或环境路由改动前 |

## 附录 A　技术与数据处理说明

### A.1 数据从哪里来

| 数据 | 来源/位置 | 用途与边界 |
|---|---|---|
| 本地日线 | `<TDX_ROOT>/vipdoc/{sh,sz,bj}/lday/*.day` | 前复权后的收盘/最低序列；先刷新。路径按 sh6/sh68/sz0/sz3/bj 规则识别 |
| 除权除息 | `<TDX_ROOT>/T0002/hq_cache/gbbq` | 类别 1 事件，参与 `qfq` 前复权 |
| 最新报价 | 腾讯 `https://qt.gtimg.cn/q=...`，每批 50 只，GBK | 取名称、现价、时间、涨跌幅、最低价；只追加/替换最后一个点，不补中间日 |
| 财务 | `reports/tdx_financial_cache` 的 gpcw 专业财务包；回退 `reports/tdx_financial_cache_east` 的东财 DMSK | 当前固定 9 期（最新到 2026-09-30），已有文件不自动刷新；公司名称取周期名称映射 |
| 长历史缓存 | `reports/long_history/<symbol>.json`；云端 `reports/cloud_cache/bars.sqlite` | 只读补缺；云端外部 K 线腾讯优先、Baostock 回退 |
| 名称/证据 | `reports/scan_all_a_tdx_financial_v4/scan_condition.json`、`reports/cninfo_parser_v2/cells.json` | 名称和巨潮证据状态；证据标签当前有 U1 问题 |

### A.2 财务条件 CWTJ（精确版）

最新到最旧报告期索引为 0…8，`v` 为 TTM 扣非、`q` 为单季扣非（单位换算前为万元）：

- 条件1：`v0>10000`、`v1>10000`、`v2>10000`；`v3` 有限且非 0；`v4..v7` 全部有限；`v0>max(v4..v7)`；`g1=(v0-v1)/|v1|×100≥5`、`g2=(v1-v2)/|v2|×100≥3`、`g3=(v2-v3)/|v3|×100≥3`、`g1+g2+g3≥15`。`v8` 目前不参与。
- 条件2：`q0` 对 `q4`、`q1` 对 `q5`、`q2` 对 `q6`，六值有限且三个基期非 0；三个 `(本期-同期)/|同期|×100≥10`。
- `CWTJ = 条件1 AND 条件2`。缺失不补 0，负基数用绝对值当分母。

### A.3 技术条件（选股层）

三组固定计算：第1组 p=1（64N/32N/16N）、第2组 p=2（128N/64N/32N）、第3组 p=4（256N/128N/64N）；`F=MA(C,pN)`、`M=MA(C,2pN)`、`S=MA(C,4pN)`。

- `JX_B`：快线、中线持续位于慢线上方，当前慢线不低于参考点；不是普通金叉或交叉。
- `DBL`：父级转上后，子级快线高点以来所有子级向下根的 `SUM_DEV` 最小值作参考；当前子级向下根的 `SUM_DEV` 必须严格大于该值，相等不算。它不是任意分支标记。
- 势上段下三组：基础条件分别是 `64N↑+JX64、32N↑+JX32、16N↓`；`128N↑+JX128、64N↑+JX64、32N↓`；`256N↑+JX256、128N↑+JX128、64N↓`。每组再走“向下笔当根大小DBL”或“向上笔历史上最近向下笔末根大级别DBL并在第一次小级别向下过程中”，三组任一命中即可。
- 势上段上向下笔三组：基础条件为上述三档全部改为箭头向上、JX不变；每组再走“大笔向下且是锚级别向上以来第一次大笔向下+当根小级别DBL”或“大笔向上、前一个向下笔是该锚以来第一次、当根小级别向下、处于大笔向上以来第一次小级别向下”；前者只要小级别DBL，后者不需DBL。
- 基础限制 A/B：势上段下只有第一段向下豁免，否则要前两段同级别向上的段末 `SUM_DEV` 抬高且当前向下段低点高于前一次完整低点；势上段上第1、2段豁免，第3段起要较近的向上两段的 `SUM_DEV` 抬高且较近的向下两段完整低点抬高；均严格大于，缺参考段不通过。
- 最终：`CWTJ AND（势上段下三组任一命中 OR 势上段上向下笔三组任一命中）`。逐组完整分支、第一次过程定义、所有证据字段及文档/实现边界以 `定义/三个技术条件口径.md` 和 `tas/engine/condition.py` 为准。

### A.4 报告怎么装配和发布

- `build_current_records.py` 把四份输入合成 `current_full.json`：财务 `ttm` 取原数组 `3,2,1,0` 并转亿元；`single` 取 `6,5,4,2,1,0`（上年同期三季+最近三季）并转亿元；排序为 TTM 本季、g1、g2、g3 降序、代码升序。HTML 每只股票一卡，浏览器可筛组/搜索；CSV 由 `selection_report.py` 按同序展开为“股票×命中组”，同一股票多组共用序号，输出 17 列。
- 本地发布先生成 `reports/realtime/.realtime.staging-*` 五件，核对 `current_full.rows == hit_count` 和暂存恰有一个 HTML；再备份正式旧五件及同一数据日期、不同命中数的旧 HTML，逐个替换。任何替换异常都会回滚已移动文件并重新抛出。它在功能上是“暂存+顺序替换+回滚”，**不是一次系统调用的真正原子目录切换**，替换瞬间仍可能出现短暂混合版本；回滚自身若再次失败，`finally` 仍会删备份目录，这是需要维护者留意的边界。
- 成功后才尝试删除旧 `realtime_scan.md`；清理模块按保留期清旧产物，不删 Git 跟踪文件、受保护财务/证据目录和当前报告。数据库/财务缓存/长历史/证据为保留区；`reports/cloud_real` 不在保护名单，超过 24 小时可能被清。

## 附录 B　常用验证与恢复命令

```powershell
python -m pytest -q
python scripts/check_docs.py
python scripts/versionctl.py verify
python scripts/cleanup.py
python scripts/bootstrap_baseline.py verify
```

- 首次/新环境缺失基线文件时，`realtime_scan.py` 会从 `baseline/` 封存归档补齐 57 个文件；已有不同内容不覆盖；同环境已初始化后即使再缺文件也不会自动补，需要手工 `python scripts/bootstrap_baseline.py restore`。该归档不刷新数据，也不等于重新算出来。
- 长历史补缺：`python scripts/prefetch_long_history.py --from-scan`，再重跑选股。实时循环不联网补长历史，只读缓存。
- 报告版本与旧结果：每次重跑替换 `reports/realtime` 同名五件；需要保留历史报告先另存，并标清日期和当时版本。
