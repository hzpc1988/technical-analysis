# AGENTS.md —— 给 AI 执行者的开工须知

> **用途**：任何 AI 进入本仓库，开工前先读这一页。用户只输出标的，你把活干完。
>
> **纪律**：只做甲方要求的三个技术条件（均线组方向及力度 / 背离 / 均线多头及空头）；不擅自扩展。

---

## 一、用户怎么说，怎么跑

| 用户说 | 你跑 |
|---|---|
| 只有一个标的词（`600519` / `茅台` / `沪深300` / `AAPL`） | `python analyze.py <标的>` |
| 「分析/看下/跑一下」+ 标的 | `python analyze.py <标的>` |
| 「扫描」+ 多个标的 | `python analyze.py <标的...>`（只出读数） |
| 「按条件1扫描」+ 股票池 | `python scripts/scan_condition.py --universe <文件> --limit <N>` |
| 「全A按条件1扫描」 | 在线：`scan_condition.py --all-a --source eastmoney`；快速：先 `prefetch_bars.py --all-a`，再 `scan_condition.py --all-a --local-data <目录>` |
| 「帮助/怎么用」 | `python -m tas --help` |
| 认不出 / 多义 | 打印用法或列候选，**不猜**；退出码 2 |

**附加参数**（用户明确说了才加）：

| 用户说 | 参数 |
|---|---|
| 生成报告 | `--html reports/<标的>_技术面.html` |
| 不要联网 | `--offline` |
| 先验证流程 | `--synthetic` |
| 换主组 | `--group-set 第2组` / `2倍组`（三组始终都算） |
| 从某年开始 | `--start 2018-01-01` |

## 二、标的写法

- A 股个股：`600519` / `sh600519`；A 股指数必须带前缀（`sh000001`）；
- ETF：`510300` / `159915`；港股：`00700` / `0700.HK`；美股：`AAPL` / `BRK.B`；全球指数：`^IXIC`；
- 中文别名内置（茅台/沪深300/hs300）；其它中文名联网查，多义列候选，不猜。

## 三、跑之前（会话第一次）

```bash
python -m tas selftest        # 离线自检：注册表 + 合成数据全链路 + 报告
python -m tas dimensions      # 维度状态（planned = 预留未实现）
python -m tas providers       # 数据能力与供应方
```

## 四、汇报必须包含

1. **四层方向（每组）**：势 / 段 / 笔 / 分型；三组都要报，不能只报第1组；
2. **共振**：四项同向 / 分歧 / 含无方向；
3. **力度**：段与势的力度状态（极强/强/中/弱/极弱）与同向力度比；
4. **背离**：底背离 + 顶背离（镜像扩展）五档是否成立；
5. **均线多头**：JX_32N/64N/128N/256N 哪些成立（空头镜像可选）；
6. **数据截止日**与全部降级项；
7. 报告路径（若生成 HTML）。

**禁止措辞**：「看涨/看跌」「建议买入/卖出」「目标价」「预计收益」「收益承诺」。


## 五、改代码的规矩

| 规矩 | 原因 |
|---|---|
| 基础口径只服从 `定义/分型笔段势-均线组-方向-力度.md` | 交付包 v10 验证过 |
| 背离/均线多头只按甲方公式；新增口径先写文档 | 不自造 |
| 测试全部离线、确定性 | 数据源会变 |
| 分层依赖只能向下（`tests/test_architecture.py`） | 保持可扩展 |
| 任何改动先 `versionctl change`，发布用 `release` | 版本唯一入口 |
| 不手改版本号 / 不手改已归档 `versioning/**` | 账本会校验 |

## 六、版本管理

```bash
python scripts/versionctl.py change --kind <feat|fix|docs|...> --note "..."
python scripts/versionctl.py verify
python scripts/versionctl.py release --note "对外说明"
python scripts/auto_release.py --task-end      # 任务收尾：有改动立即发车
python scripts/publish_gitee.py                # 发布并回读校验（首次 --force）
```

## 七、验证工具（可选）

```bash
python scripts/validate_divergence.py --symbols 600519 sh000001   # 事件研究
python scripts/cross_market_check.py --symbols 600519 --frames 1,4,16
python scripts/bench_divergence.py
python scripts/divergence_alert.py --symbols 600519 --notify
```

## 八、数据与降级纪律

| 场景 | 正确做法 |
|---|---|
| 网络失败 | 报中文原因；建议 `--offline` / `--synthetic` |
| 样本不足 | 维度标 `degraded`，报告显示「样本不足」 |
| 第3组「势」缺 1024 根 | CLI 已自动向前补历史；仍不足时明确说明，不用第1组冒充 |
| planned 维度 | 明确说「尚未实现」，不产出假数据 |
| 合成数据 | 报告横幅 + 汇报说明 |
