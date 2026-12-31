# AGENTS.md（AI 开工须知）

## 先看这里

这个仓库做 **A 股技术条件 + 财务约束筛选**，只做计算，不预测收益，不构成投资建议。

推荐顺序：**先财务，后技术**。财务条件筛掉大多数股票，技术只对候选计算。

## 设计定位（硬约束）

- 通达信只是**最初借鉴**的公式思路，不是日常参考、不是兼容目标、不是权威。
- 抄来的那一个公式：允许“基本兼容”作为最低基线，不要求异常边界逐位照抄。
- 仓库生产默认：**安全、精确、可解释的增强语义**，优先于通达信兼容。
- 精准、全面、通用、速度必须超过初始借鉴版本；速度必须用基准测试证明。
- `BARSLAST` 等无事件时，生产默认标记“无事件”，**不得伪造 0**；通达信 0 只允许出现在显式基线适配器中。
- 任何“与通达信一致”的说法，必须注明是基线对拍，不能作为仓库目标。

## 用户怎么说，就怎么跑

| 用户说 | 做什么 |
|---|---|
| 单只代码/名称 | `python analyze.py 600519` |
| 全 A 技术扫描 | `python scripts/tdx_local_scan.py --tdx-root D:\app\new_tdx64 --out-dir reports/scan_all_a_tdx` |
| 本地选股（最新行情） | 先 `python scripts/tdx_financial_screen_all.py`，再 `python scripts/realtime_scan.py --symbols-file reports/fin_screen_all/candidates.txt` |
| 云端选股（无本地 TDX） | `python scripts/cloud_select.py --out-dir reports/cloud_real --workers 4` |
| 收盘后/回测选股 | `python scripts/tdx_local_scan.py --symbols-file reports/fin_screen_all/candidates.txt --as-of YYYYMMDD`；必须显式指定截止日 |
| 盘中持续刷新 | `python scripts/realtime_scan.py --symbols-file reports/fin_screen_all/candidates.txt --interval 60` |
| 通达信 vs 东财校验 | `python scripts/validate_financial_sources.py --financial-json ...` |
| 条件解释 | 先看 `定义/三个技术条件口径.md` 和本页 |

长历史补齐（只补数据不足股票）：

```bash
python scripts/prefetch_long_history.py --from-scan
```

补完后重跑选股；实时循环只读 `reports/long_history/` 缓存，不在主循环联网拉长历史。

## 口径

### 技术条件

势上段下三组任一命中；势上段下三组基础条件 + DBL，另新增“势上段下基础限制”；

- 第1组：64N 上 + JX_64N、32N 上 + JX_32N、16N 下；
  - 4N 向下：当根 DBL_4N + 当根 1N 向下 + 当根 DBL_1N；
  - 4N 向上：当前向上笔之前最近向下笔的最后一根 K 线 DBL_4N + 当根 1N 向下；当前必须仍处在 4N 转向上以来的第一次 1N 向下过程中。
- 第2组：128N 上 + JX_128N、64N 上 + JX_64N、32N 下；
  - 8N 向下：当根 DBL_8N + 当根 2N 向下 + 当根 DBL_2N；
  - 8N 向上：当前向上笔之前最近向下笔的最后一根 K 线 DBL_8N + 当根 2N 向下；当前必须仍处在 8N 转向上以来的第一次 2N 向下过程中。
- 第3组：256N 上 + JX_256N、128N 上 + JX_128N、64N 下；
  - 16N 向下：当根 DBL_16N + 当根 4N 向下 + 当根 DBL_4N；
  - 16N 向上：当前向上笔之前最近向下笔的最后一根 K 线 DBL_16N + 当根 4N 向下；当前必须仍处在 16N 转向上以来的第一次 4N 向下过程中。

**势上段下 基础限制**

第1组在基础条件上增加：

- 如果当前16N↓是64N↑以来第一段16N↓：直接通过；
- 如果不是第一段16N↓：
  - A：当前16N↓之前最近一段16N↑的段末 `SUM_DEV` > 再前一段16N↑的段末 `SUM_DEV`；
  - B：当前16N↓起点到当前的最低 `low` > 前一次16N↓完整过程的最低 `low`；
  - A、B 必须同时成立，严格大于，相等不通过。

第2组把 64N/16N 换成 128N/32N。  
第3组把 64N/16N 换成 256N/64N。

`SUM_DEV` 取向上段最后一根 K 线的终值；`low` 用对应小级别 K 线最低价。  
当前16N↓为第一段时豁免 A/B。参考段缺失、`SUM_DEV` 或 `low` 不可用 → 数据不足，选股不通过，并标注原因。

新增技术条件 **势上段上向下笔**：

- 势上段上第1组：64N上+JX64、32N上+JX32、16N上；
  - 情形1：4N↓ + 当前仍处在16N向上以来第一次4N向下过程中 + 当根 DBL_1N；
  - 情形2：4N↑ + 前一个4N向下是16N向上以来第一次4N向下 + 1N↓ + 当前仍处在4N向上以来第一次1N向下过程中。
- 势上段上第2组：128N上+JX128、64N上+JX64、32N上；8N/2N、32N 同理。
- 势上段上第3组：256N上+JX256、128N上+JX128、64N上；16N/4N、64N 同理。
- 情形1 的 DBL 已包含小级别方向；情形2 不需要 DBL。
- 最终：`CWTJ AND（势上段下三组 OR 势上段上三组）`。

**势上段上 基础限制：**

- 当前16N/32N/64N↑是锚级别向上以来第1段或第2段：直接通过；
- 第3段及以后：
  - A：当前向上之前最近一段同级别向上的段末 `SUM_DEV` > 再前一段同级别向上的段末 `SUM_DEV`；
  - B：当前向上之前最近一段同级别向下的完整过程最低 `low` > 再前一段同级别向下的完整过程最低 `low`；
  - 参考向上/向下段的起点不得早于锚级别向上锚点（起点等于锚点允许）；
  - 严格大于，相等不通过。
- 第2组用 32N↑/32N↓、锚128N；第3组用 64N↑/64N↓、锚256N。
- 参考段、`SUM_DEV`、`low` 不可用 → 数据不足，选股不通过并标注原因。

### 财务条件

`CWTJ = 财务条件1 AND 财务条件2`：

- 条件1：最近 3 季 TTM 扣非 >1 亿、环比上涨、满足 `g1>=5,g2>=3,g3>=3,sum>=15`、本季为近 8 季最高；
- 条件2：最近 3 季单季扣非同比均 >=10%；
- 负基数：分母取 `|前值|`；前值=0 不可定义。

最终：`技术条件 AND CWTJ`。

## 数据

- 行情/复权：通达信本地 `vipdoc` + `gbbq`；
- 财务：通达信专业财务包；
- 校验：东财 DMSK；
- 差异仲裁：巨潮目标报告原文。

通达信与东财可能同源，`TDX=东财` 只能写“同源双查一致”，不能写“独立双源确认”。

## 改代码规矩

1. 口径以 `定义/` 下的文档为准；
2. 改完跑离线测试：`python -m pytest tests -q`（或项目现有测试命令）；
3. 代码改动准备交付前走自动收尾：`python scripts/finalize_task.py --kind fix --scope <范围> --note "<说明>"`；它会自动清理、刷新 `文件索引.md`、登记未记账改动、调用 `auto_release.py --task-end` 发版提交，再调用 `publish_gitee.py` 推送并回读校验、同步本地 `origin/master` 跟踪引用，最后再次清理。不要只手工跑 `versionctl release` 就结束；
4. 不编造数据；缺失就标缺失，不用别的源硬填。

## 输出

- `scan_condition.csv/json/md`：选股结果；
- `financial_candidates.json`：财务候选；
- `validation.json/csv`：双查与仲裁状态。

## 边界

- 通达信数据要先刷新；
- 财务数据是加工后的专业包，不是原始公告；
- 巨潮仲裁只处理差异股，未完成不冒充通过；
- 不提供买卖建议、目标价、收益预测。

若数据开始时 64N/128N/256N 已经向上、没有看到“由下转上”的前一根，则以首个有效向上根作为本轮向上起点，不判“锚点缺失”；这解决上市即首段向上的股票。

## 远端同步（只读/分阶段）

```bash
python scripts/remote_status.py        # 本地 HEAD/工作区 vs Gitee 发布清单
python scripts/remote_pull.py          # 只拉变化到 reports/sync_staging，不改工作树
```

不自动覆盖本地；远端更新先到 staging，审查后再人工同步。发布仍走 `scripts/publish_gitee.py`。

只读状态、远端拉取与发布都只能通过 `scripts/gitee_auth.py` 读取私人令牌（`GITEE_TOKEN`/`GITEE_USER` 或 `versioning.json.publish.gitee.credential_file`），并经 `Authorization: Bearer` 请求头发送；令牌不进 URL、不打印、不入库。只有环境变量和 `credential_file` 都未配置才允许退回匿名低额度；一旦配置路径却缺失/不可读/格式错会失败关闭，绝不静默匿名。401（凭据无效）、403（匿名额度/WAF/权限）、429（限流）分开提示，403/401 不盲目重试；`tests/test_gitee_auth.py` 的结构守卫禁止新增绕过统一认证的 Gitee HTTP 调用。

## 自动安全对齐

```bash
python scripts/session_start.py        # 只检查
python scripts/session_start.py --auto # 仅在远端是本地后代、工作区干净时 fast-forward
```

`safe_apply` 应用后跑完整门禁；失败自动回滚到旧 HEAD。不自动合并分叉，不自动 force。

## 本地基线（云端封存、逐文件校验、从零恢复）

`reports/` 中受 `cleanup_policy.json` 保护的 57 个基线文件不在普通 Git 跟踪范围，但已按字节封存到仓库的 `baseline/`（`manifest.json` + `tas-baseline-20261216.zip`），随版本发布到 Gitee。这里明确区分：

- **封存还原**：删光本地 `reports/` 后 `python scripts/bootstrap_baseline.py restore` 可逐字节恢复 57 个基线文件并校验大小/SHA-256；这是 100% 可验证的恢复，不夸大成“重新联网算出来”。
- **重算**：`tdx_financial_cache`/`fin_screen_all` 等有仓内生成器，但外部数据可能修订；`cninfo_*` 证据、旧验证汇总、对账/人工证据没有完整原始输入与仓内 writer。当前不宣称能从外部源重算出旧基线。

```bash
python scripts/bootstrap_baseline.py verify    # 只读：校验归档 + 本地基线
python scripts/bootstrap_baseline.py restore   # 从封存归档恢复；默认拒绝覆盖不同的已有文件
python scripts/bootstrap_baseline.py restore --force  # 明确要求覆盖为封存基线
python scripts/bootstrap_baseline.py snapshot --id tas-baseline-YYYYMMDD  # 有意更新基线后重新封存
```

`session_start.py` 与 `realtime_scan.py` 仅在**新机器/新终端/新 Python/新仓库路径的首次运行**（环境指纹首次）自动从封存归档重建缺失基线，并把初始化状态写到克隆本地 `.git/tas_runtime/baseline-env-<指纹>.json`（不进受跟踪树；重新 clone 同路径的新 `.git` 无旧状态，仍会自动重建）；无 `.git` 时落仓库外可写运行时目录（默认 `<仓库父目录>/.tas_runtime/...`，或 `TAS_RUNTIME_DIR` 指定）。同一环境后续运行只读跳过，不重复扫描/恢复。已有文件内容不同绝不覆盖。同一环境需要重新恢复时显式运行 `bootstrap_baseline.py restore`；`ensure_baseline()` 仅补缺失，不覆盖正在使用的实时结果。详细来源/重算能力清单与换机步骤见 `docs/基线重建.md`。

## Python 环境自动安装（仅新机/新终端首次）

`scripts/bootstrap_env.py` 负责在新机器、新 Python 解释器或新仓库路径**首次运行时**自动安装 Python 依赖；已就绪后每次只做轻量导入/版本探测，**不再 pip、不重复写环境**。

- 顺序：当前解释器已就绪 → 用 `TAS_DEPS_DIR` 指定目录 → 仓库父目录共享 `_deps`（本工作区已有）→ 项目专属可写运行时目录自动安装。
- 默认安装到 `<仓库父目录>/.tas_runtime/<repo>-<hash>/deps-<python指纹>`；父目录不可写则回退 `~/.tas_runtime/...`；可用 `TAS_RUNTIME_DIR` 指定可写根。**不写系统 Python、不写 Program Files、不需要管理员权限、不写仓库跟踪树**。
- 自动安装 `core` + `cloud` 运行依赖（numpy/pandas/dulwich/pytdx/tdxdata/baostock/pymupdf/pdfplumber）；`dev`（pytest/pyflakes）与 `all` 可手工 `python scripts/bootstrap_env.py ensure --groups dev`。
- `analyze.py`、`session_start.py`、`realtime_scan.py`、`cloud_select.py`、`tdx_local_scan.py`、`tdx_financial_screen_all.py`、`validate_financial_sources.py`、`prefetch_long_history.py`、`auto_release.py`、`publish_gitee.py`、`remote_status.py`、`versionctl.py`、`cleanup.py` 作为 CLI 启动时接入守卫；pip 仅首次缺失时调用，失败明确退出 2 并保留日志，不把 ImportError 留到后面。
- 手工探测/安装：`python scripts/bootstrap_env.py check`（只读） / `ensure`（缺失才安装）。自动化测试见 `tests/test_bootstrap_env.py`，详细说明见 `docs/Python环境自动安装.md`。

## 零 Python 新机安装（Windows x64 + PowerShell）

新机完全没有 Python/Git 时，用仓库根 [setup.ps1](setup.ps1) 一条命令：自动发现 Python，找不到才下载官方 embeddable Python 3.13.1（固定 SHA-256）并装私有 pip，全部写入可写运行时；不改 PATH/注册表/系统 Python。随后由便携 Python 调 `remote_sync.py install` 从 Gitee 逐文件校验安装，再 `bootstrap_env.py` 装依赖到可写运行时、`bootstrap_baseline.py init-environment` 恢复基线、跑 `tas selftest`。可选 `-GiteeTokenFile` 私密导入令牌到仓库外；不打印令牌。只读安装副本可匿名读取 Gitee，普通开发 clone 仍失败关闭。`remote_sync.py` 安装副本写 `.tas_install.json`，只允许覆盖未修改文件；本地修改需 `--force`。详细用法/实测见 `docs/零Python安装.md`，测试见 `tests/test_zero_python_setup.py`。

`setup.ps1` 结尾和换机首次 `session_start.py`/`realtime_scan.py` 会提醒：安装通达信并下载更新数据（默认 `D:\app\new_tdx64`，其他路径用 `--tdx-root`）、配置确认 Gitee 令牌（只读使用无需写令牌）；每环境只提醒一次，不阻断主流程。

## 云端外部源选股

本地默认选股不变；仅在没有本地 TDX 时用：

```bash
python scripts/cloud_select.py --out-dir reports/cloud_real
```

数据：东财 DMSK 财务 + 腾讯长历史 K 线（失败回退 Baostock）。
不读取、不修改 D:\app\new_tdx64；结果写独立 reports/cloud_* 与缓存。

## 本地残留清理（随代码发布，自动收尾）

Gitee 只收 Git 跟踪内容；`reports/` 旧运行产物、`__pycache__`、pytest 临时目录与工作区父目录的 TAS 测试遗留会随使用重新产生。规则由仓库内 `scripts/cleanup.py` + `scripts/cleanup_policy.json` 定义并随版本发布，优先级高于任何工作区外的手写清理脚本。

```bash
python scripts/cleanup.py            # 只读计划（默认，不删）
python scripts/cleanup.py --apply    # 真正清理
python scripts/cleanup.py --json     # 机器可读清单
```

- **自动收尾**：`analyze.py` 结束（成功或异常）自动调用清理；`realtime_scan.py`、`cloud_select.py`、`tdx_local_scan.py`、`tdx_financial_screen_all.py` 以及实际执行的 `auto_release.py` / `publish_gitee.py` CLI 成功结束后也会调用。清理 best-effort，失败只提示、绝不改变主任务退出码。代理完成代码/文档改动并准备交付前，必须跑一次 `scripts/finalize_task.py`（内部就是清理 + 登记 + `auto_release.py --task-end` + `publish_gitee.py` + 再清理），不要只手工 `versionctl release`，否则不会自动补元数据提交、推送和终态清理。
- **保护边界**：Git HEAD/索引跟踪文件、`.git`、符号链接目标永不删；`cleanup_policy.json` 的 `protected_reports`（财务缓存、财务候选、巨潮证据、双源验证、对账、长历史）与最新 `reports/realtime` 结果永久保留；`versioning/` 的告警、自动化、发布状态、背离去重状态是活运行态，不按旧文件清。
- **保留期**：普通 `reports/` 旧试验、根目录 `*.log`、历史发布 sidecar、工作区 `tas-report-test-*` / `tas-clean-*` 只有整项超过 24 小时才清；新生成结果先保留，避免误删正在使用或刚交付的报告。`__pycache__`、`*.pyc/*.pyo`、pytest 临时目录可再生，立即清。
- **安全失败**：无法核验 Git 跟踪清单（dulwich 或 git ls-files 都不可用）时拒绝删除并退出 2；删除失败退出 1 并逐项报告。详细策略、参数和测试见 `docs/本地清理规则.md` 与 `tests/test_cleanup.py`。

## 报告交付

HTML 报告保留中文描述文件名，例如 `基础财务条件与技术条件选股_19只_2026-12-11.html`；给用户时用文件卡片（present），不要只贴路径链接。
