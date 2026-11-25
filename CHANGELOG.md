# CHANGELOG

## 2.0.0（2026-11-25）· 列车 2026.11.25-3

auto-release：定时自动发车

### 破坏性变更
- [cleanup] 清理未要求功能：删除评分/选股/因子/规则层、选股规格、股票池、screen/scan/session 入口与相关测试文档；仓库只保留三个技术条件

## 1.8.0（2026-11-25）· 列车 2026.11.25-2

auto-release：定时自动发车

### 新功能
- [alignment] 新增均线多头（甲方 JX 条件）：显式区间状态机/相对容差/精确参考点/逐档状态事件/镜像空头；维度报告接入

## 1.7.0（2026-11-25）· 列车 2026.11.25-1

auto-release：定时自动发车

### 新功能
- [validation] 五项专业验证：事件研究/多周期跨市场/组合描述/性能基准/背离告警；背离引擎性能优化（补偿求和预计算，800根0.58s→0.23s）

## 1.6.0（2026-11-13）· 列车 2026.11.13-15

auto-release：定时自动发车

### 新功能
- [divergence] 背离 v2：以通达信为基准，补偿求和/NaN掩码/O(n)窗口/双向镜像/可配置档位/事件与质量标记；独立参考、镜像、截断不变性测试

## 1.5.1（2026-11-13）· 列车 2026.11.13-14

auto-release：定时自动发车

### 修复
- [report] 单标的分析彻底不展示自造评分（按 rank 判定，仅选股结果展示）；测试同步

## 1.5.0（2026-11-13）· 列车 2026.11.13-13

auto-release：定时自动发车

### 新功能
- [divergence] 按甲方通达信公式逐行复刻底背离 DBL_1N..16N：引擎/维度/报告/口径文档；评分与选股降级为早期示例，单标的报告不再展示自造评分

## 1.4.0（2026-11-13）· 列车 2026.11.13-12

auto-release：定时自动发车

### 新功能
- [publish] 新增 Gitee 发布：git 原子 push + 回读三级一致性校验（树/快照/标签），状态落盘与告警；发布清单与凭据不入库

## 1.3.2（2026-11-13）· 列车 2026.11.13-11

auto-release：定时自动发车

### 文档
- [automation] 明确任务收尾的可执行定义：4条判据+收尾固定动作+例外；写入 AGENTS/SKILL/方案

## 1.3.1（2026-11-13）· 列车 2026.11.13-10

auto-release：定时自动发车

### 文档
- [automation] 自动化实测记录：task_end 在最小间隔内仍立即发车（v1.3.0→v1.3.1）

## 1.3.0（2026-11-13）· 列车 2026.11.13-9

发车方式升级：默认任务收尾即发（task_end），不再依赖闹钟

### 新功能
- [automation] 新增 task_end 触发模式：任务收尾即发车（不等定时、不靠闹钟）；默认 trigger_mode=task_end，保留 schedule/manual

## 1.2.2（2026-11-13）· 列车 2026.11.13-8

自动化易用性修复：无计划任务权限时给出一键安装脚本

### 修复
- [automation] 任务计划权限失败时生成一键安装/卸载 PS1 脚本（管理员执行一次即可）+ 回归测试；文档同步

## 1.2.1（2026-11-13）· 列车 2026.11.13-7

auto-release：定时自动发车

### 文档
- [versioning] 版本管理方案：补自动化实测记录模板（定时发车/失败回滚通知/安装任务）

## 1.2.0（2026-11-13）· 列车 2026.11.13-6

自动化上线：定时发车、失败自动回滚与通知（人只决定改什么、发不发）

### 新功能
- [versioning] 自动化层：定时自动发车（auto_release/任务安装）+ 发布全程事务回滚 + 失败告警/可选 webhook 通知

## 1.1.4（2026-11-13）· 列车 2026.11.13-5

### 文档
- [versioning] 交付说明：版本管理证据改为非自指表述（避免每次发布后过期）

## 1.1.3（2026-11-13）· 列车 2026.11.13-4

### 修复
- [versioning] CHANGELOG 段间距根因修复（发布写入不再产生连续空行）+ 历史格式归一 + 回归测试

## 1.1.2（2026-11-13）· 列车 2026.11.13-3

### 文档
- [versioning] 版本管理收尾：CHANGELOG 段间距归一、交付说明去除过期版本引用（文档车）

## 1.1.1（2026-11-13）· 列车 2026.11.13-2

### 修复
- [versioning] 发布门禁失败自动回滚载体/规格/CHANGELOG（防半发布）；CHANGELOG 段间距修正；新增回滚回归测试

### 文档
- [versioning] 版本管理 V2 文档：R24-R26 决策记录、首车实测、质量证据与失败回滚说明

## 1.1.0（2026-11-13）· 列车 2026.11.13-1

版本管理 V2 上线：迭代不升版本、发布列车聚合、内容寻址回滚、无 git 可工作；面向后续超高频迭代与多技能协同

### 新功能
- [versioning] 版本管理 V2：三轨五轴（迭代片段+发布列车+内容寻址），新增 versionctl 与超高频迭代规范文档

## 1.0.0（2026-11-13）首版

**范围**：从交付包《分型笔段势-均线组-方向-力度》v10 出发，建成可迭代、可扩展的
“技术面分析与选股技能”；本期交付技术面完整链路 + 三类未来维度的冻结接口占位。

### 新增

- **契约层**（`tas/contracts/`）：`Instrument/BarFrame/Direction/LEVELS`、能力与供应方协议
  （行情 / 基本面 / 资金面 / 基金档案 / 指数成分 / 宏观 / 一致预期）、`LevelReading/SegmentPower/
  StrengthReading/StrengthProfile/Signal/DimensionResult/Candidate/ScreenResult/RunManifest`、
  通用插件注册表、唯一 JSON 互操作出口（NaN→null、确定性哈希）。
- **数据层**（`tas/data/`）：代码识别（A 股/ETF/指数/港股/美股/全球指数/可转债/期货）、
  清洗规则（0 值行/OHLC 矛盾/开头负价）、多供应方回退（本地 → 腾讯 → 可选 akshare；
  **合成供应方只在显式 `--synthetic` 模式进入链路**，绝不在真实模式静默兜底）、
  腾讯双域名互备（`web.ifzq.gtimg.cn` 偶发 501 时自动切 `ifzq.gtimg.cn`）、
  PIT 截断、磁盘缓存、`DataFeed` 门面与并发送达、股票池加载。
- **计算内核**（`tas/engine/`）：交付包 v10 逐行等价移植（均线组/方向/8 类/离差/分段），
  三路互证（主实现/公式直译/精确有理数）、全量检验脚本；**新增力度模块**：
  段统计（`POWER = |MEAN_DEV| / |S_end|`）、同向/反向段力度比、状态分档、动量、标记。
- **维度插件层**（`tas/dimensions/`）：`AnalysisDimension` 协议 + 上下文 + 结果构造工具；
  技术面维度（四层读数/力度/最近 8 类区间/因子/信号/证据/技术状态分）；
  基本面 / 基金指数 / 资金面三个 **planned 占位**（返回 `unsupported`，不产假数据）。
- **因子与选股管线**（`tas/factors/`、`tas/screening/`）：因子协议与截面分位归一、
  技术面内置因子；声明式选股规格（股票池/数据/维度/过滤/评分/选择）、规则注册表、
  维度+因子加权评分、失败隔离管线、四件套输出（CSV/CSV/JSON/MD）。
- **报告层**（`tas/report/`）：单文件 HTML（内联 CSS、无外链、段落可注册、未知段落通用兜底、
  合成/降级横幅）、终端摘要；段落渲染器注册表。
- **技能接口层**（`tas/cli.py`、`tas/skill/triggers.py`、`tas/skill/resolve.py`、`analyze.py`/`screen.py`/`scan.py`）：
  裸标的/选股/扫描/帮助触发词路由；标的解析三层降级（内置别名 → 代码归一 → 腾讯 suggest 联网查询，
  多义列候选不猜）；`analyze/screen/scan/dimensions/providers/spec/selftest/version` 命令；
  `--offline` / `--synthetic` / `--html` / `--json` 等参数；退出码约定。
  （顶层选股脚本命名为 `screen.py`，避免 `select.py` 遮蔽 Python 标准库 `select`。）
- **规格**（`spec/`）：`selection/technical_baseline.json`（基线选股，draft）、
  `technical/default.json`（评分权重，draft）、`strength/default.json`（力度阈值，draft）、
  `universe/sample_cn.json`（示例池）。
- **文档**：`SKILL.md`、`AGENTS.md`、`.ta-skill.json`、`架构论证方案.md`、`论证过程记录.md`、
  `定义/力度与选股口径-v1.md`、`README.md`。
- **治理**：`VERSION`、`manifest.json`、`scripts/build_manifest.py`、`scripts/check_integrity.py`、
  `scripts/ci_check.py`；测试金字塔（契约/引擎/力度/数据/维度/因子/管线/报告/架构/扩展接口/CLI/标的解析）。
- **测试环境加固**：`tests/conftest.py` 覆盖 pytest `tmp_path`/`tmp_path_factory`，
  改用仓库下 `.pytest_tmp/` + 默认权限（规避 Windows 沙箱 0o700 → WinError 5）；离线测试全部可跑。

### 口径说明

- 基础定义（分型/笔/段/势、均线组、方向、8 类、离差、分段）**零改动**，与交付包 v10 一致；
- 力度比较 v1 与选股规则 v1 均为**基线草案**，阈值/权重/规则待甲方逐期迭代；
  迭代入口：`spec/*.json`（改数值不改代码）、注册表（新增因子/规则/维度）；
- 回测、收益评价、买卖建议不在本期范围；接口位置见 `架构论证方案.md` §十二.5。

### 已知边界

- 默认腾讯行情单次约 800 根日线，第 3 组「势」需 `1024·N` 根，数据不足时降级标注；
- 基本面 / 基金指数 / 资金面维度为 planned 占位，`enabled=true` 时会告警并跳过；
- 免费数据源可能变更/限流：失败显式报错，缓存与本地文件可兜底。

### 测试

见 `README.md` §六。核心闸门：`pytest tests -q`、`python scripts/check_integrity.py`、
`python -m tas selftest`。
