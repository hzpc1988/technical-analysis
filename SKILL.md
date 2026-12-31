---
name: technical-analysis-stock-selection
description: >-
  技术面分析（分型/笔/段/势 · 9 组均线组 · 方向 · 力度 · 背离 · 均线多头），
  单股技术分析不跑财务条件；选股必须先通过 CWTJ（扣非TTM环比 + 单季扣非同比）。
  用户在对话框里发出**任何单独的股票/ETF/指数代码或名称**（如「600519」「茅台」「沪深300」「AAPL」，
  哪怕只有一个词、没有任何动词）一律视为「对该标的技术面分析并出报告」，直接开跑；
  不要反问要什么，不要只复述行情，不要问怎么取数。
  用户说「扫描」+ 多个标的 → 批量读数。
  单股分析默认打印终端摘要，指定 --html / --json 时另存；本地选股输出 HTML、CSV 与 JSON；云端备用也输出 HTML、CSV 与 JSON（CSV 文件名为 cloud_scan.csv）。
  单股技术面分析不计算 CWTJ；选股必须先通过 CWTJ 财务条件；不预测收益。
version: 2.30.20
---

# 技术面分析技能（TAS）

**一句话**：输入「600519」，默认得到分型/笔/段/势四层方向、均线读数、8 类区间、离差、
段级力度比较、背离、均线多头；加 `--html` 才另生成可离线打开的单文件 HTML 报告。

> 只做**指标计算与读数**；不预测收益，不构成投资建议。

## 触发词（与 `tas/skill/triggers.py` 同步，`tests/test_triggers.py` 校验）

| 用户说 | 执行 |
|---|---|
| `600519` / `茅台` / `沪深300` / `AAPL`（没有任何动词的标的） | `python analyze.py <标的>` |
| `分析` / `技术面分析` / `看一下` / `看下` / `跑一下` / `跑` + 标的 | `python analyze.py <标的>` |
| `选股` / `选股票` / `筛选股票` / `挑选股票` / `条件选股` / `财务选股` / `技术选股` / `财务与技术选股` | 先判断环境：本地 TDX 可读 → `python scripts/realtime_scan.py`；云端/无 D 盘 → `python scripts/cloud_select.py` |
| `帮助` / `help` / `--help` / `-h` / `用法` / `怎么用` | 打印用法 |

**不猜**：认不出/多义就列候选或报错，不硬套分析。

## 三个技术条件（只做这些）

1. **均线组方向及力度**：9 组均线（1N…256N），同周期取 3 组分型/笔/段/势；方向、8 类、离差、段级力度比较；
2. **背离**：以参考通达信公式为基准，底背离原式 + 顶背离镜像扩展；补偿求和、NaN 掩码、O(n) 窗口、事件与质量标记；
3. **均线多头及空头**：参考 JX 条件（32N/64N/128N/256N）的显式区间状态机实现；空头为镜像扩展。

选股层：原三组“势上段下笔背离” + 新三组“势上段上向下笔”，任一组命中；详见 `定义/三个技术条件口径.md`。
原三组另加“非首段向下”的 A/B 限制：段末 SUM_DEV 抬高 + 当前向下段低点抬高；数据不足不通过。

## 快速上手

```bash
python -m tas selftest            # 离线自检（不联网）
python analyze.py 600519          # 单标的
python analyze.py 600519 --synthetic   # 合成数据验证链路
python analyze.py 600519 --html reports/贵州茅台_技术面.html
python analyze.py 600519 sh000001 # 批量读数（只出读数，不筛条件）
python scripts/scan_condition.py --symbols 600519 601318 --out-dir reports/scan  # 条件1扫描
python scripts/scan_condition.py --all-a --limit 100 --source eastmoney            # 全A列表 + 长历史
python scripts/prefetch_bars.py --all-a --source eastmoney --out-dir reports/tas_local_bars  # 落本地
python scripts/scan_condition.py --all-a --local-data reports/tas_local_bars --workers 4      # 本地快速扫描
# 财务先行（推荐）：全市场财务筛选 → 默认用最新行情算技术
python scripts/tdx_financial_screen_all.py --out-dir reports/fin_screen_all
# 选股前先刷新通达信；本地实时选股在每一轮扫描前检查上证指数本地日线是否够新
python scripts/realtime_scan.py --tdx-root D:\app\new_tdx64 --symbols-file reports/fin_screen_all/candidates.txt --out-dir reports/realtime
# 收盘后/回测：必须显式指定 --as-of YYYYMMDD
python scripts/tdx_local_scan.py --tdx-root D:\app\new_tdx64 --symbols-file reports/fin_screen_all/candidates.txt --as-of 20261201 --out-dir reports/tdx_financial_first
# 通达信 vs 东财双查（差异再走巨潮）
python scripts/validate_financial_sources.py --financial-json reports/tdx_financial_first/scan_condition.json --out-dir reports/fin_validation
```

## 能力边界（真假表）

| 说法 | 真假 | 说明 |
|---|---|---|
| 给代码/名称能出技术面报告 | ✅ 真 | 代码与常用别名本地解析；其它中文名联网查腾讯 suggest，多义列候选 |
| 给定股票池能按条件1扫描 | ✅ 真 | `scripts/scan_condition.py`；三组任一组命中；全A可用 `--all-a`（东方财富） |
| 无网络也能跑通全链路 | ✅ 真（合成数据） | `--synthetic`，报告顶部强制「合成数据」横幅 |
| 断网也能出旧数据报告 | ✅ 真 | `--offline` 用缓存，报告写数据截止日 |
| 基本面/资金面/基金维度 | ❌ 假（planned） | 接口预留，维度返回 `unsupported`，不产出假数据 |
| 选股各组按历史门槛判断 | ⚠️ 边界 | 第1组258根、第2组514根、第3组1026根（4×高档均线+2根方向预热）；不足对应门槛的组不可判，不拿其他组替代。少于258根时任何组都不会命中；主要选股入口会记错误。命令行历史分析会自动向前补历史 |
| 选股前本地行情新鲜度 | ⚠️ 边界 | 本地实时选股每一轮扫描前检查上证指数本地末日：最新报价日=今天→至少到上一交易日；最新报价日早于今天（盘前/周末/节假日）→至少到该报价日；明确过期退出，取不到指数/报价/交易日历只警告；不逐只检查个股、不查中间缺口 |
| 云端备用 | ⚠️ 边界 | 无本地 TDX 时用东财 DMSK + 外部长历史；五件、财务换算、排序、技术条件分支文案与本地一致，但每行状态只标“云端外部源”，没有本地双查/巨潮证据分级和完整逐组数据不足清单；报告数据日取实际最新 K 线日 |
| 顶背离来自参考原式 | ⚠️ 扩展 | 顶背离 = 底背离的镜像推导，报告中已标注“非原式” |

## 目录

| 文件 | 内容 |
|---|---|
| `AGENTS.md` | AI 执行者开工须知 |
| `财务和技术条件选股Skill方案.md` | 财务和技术条件选股的口语说明、边界、依据与验证 |
| `论证过程记录.md` | 关键取舍与验证记录 |
| `定义/分型笔段势-均线组-方向-力度.md` | 基础口径（交付包 v10，逐字保留） |
| `定义/三个技术条件口径.md` | 三个技术条件（方向力度/背离/均线多头）+ 验证方法，统一一份 |
| `README.md` | 安装、命令、测试、目录 |
| `文件索引.md` | 逐文件中文功能说明（脚本生成） |
| `CHANGELOG.md` | 变更记录 |

## 纪律

1. 基础口径只服从 `定义/分型笔段势-均线组-方向-力度.md`；
2. 不新增需求外的指标；
3. 测试全部离线、确定性；
4. 版本只走 `python scripts/versionctl.py change/release`，不手改版本号。
