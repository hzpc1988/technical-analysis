# 技术面 + 财务约束选股（TAS）

一句话：**用通达信本地日线和财务数据，先在财务上筛掉大多数股票，再对剩下的股票算技术条件。**  
只做计算和筛选，不预测收益，不构成投资建议。

---

## 1. 这个仓库能做什么

### 技术条件（三组任一命中）

势上段下三组基础条件 + DBL；另新增“势上段下基础限制”；

| 组 | 基础条件 | 4N/8N/16N 向下 | 4N/8N/16N 向上 |
|---|---|---|---|
| 第1组 | 64N上+JX64、32N上+JX32、16N下 | 当根 DBL_4N + 1N向下 + 当根 DBL_1N | 当前向上笔之前最近向下笔最后一根K线的 DBL_4N + 1N向下（且当前仍处在4N向上以来的第一次1N向下过程中） |
| 第2组 | 128N上+JX128、64N上+JX64、32N下 | 当根 DBL_8N + 2N向下 + 当根 DBL_2N | 当前向上笔之前最近向下笔最后一根K线的 DBL_8N + 2N向下（且当前仍处在8N向上以来的第一次2N向下过程中） |
| 第3组 | 256N上+JX256、128N上+JX128、64N下 | 当根 DBL_16N + 4N向下 + 当根 DBL_4N | 当前向上笔之前最近向下笔最后一根K线的 DBL_16N + 4N向下（且当前仍处在16N向上以来的第一次4N向下过程中） |

三组始终都算；任一组命中即可。

**势上段下 基础限制：**

- 当前16N↓（第2组32N↓、第3组64N↓）是锚级别向上以来第一段向下：直接通过；
- 不是第一段：
  - A：本次向下之前最近一段向上的段末 `SUM_DEV` > 再前一段向上的段末 `SUM_DEV`；
  - B：本次向下起点到当前的最低 `low` > 前一次向下完整过程的最低 `low`；
  - A、B 必须同时成立，严格大于，相等不通过。
- `SUM_DEV` 取段末终值；参考段缺失、`SUM_DEV` 或 `low` 不可用 → 数据不足，选股不通过并标注原因。


### 新增技术条件：势上段上向下笔

| 新组 | 基础条件 | 情形1（笔向下） | 情形2（笔向上） |
|---|---|---|---|
| 势上段上第1组 | 64N↑+JX64、32N↑+JX32、16N↑ | 4N↓ + 16N向上以来第一次4N向下过程中 + DBL_1N | 前一个4N向下是16N向上以来第一次4N向下 + 1N↓ + 4N向上以来第一次1N向下过程中 |
| 势上段上第2组 | 128N↑+JX128、64N↑+JX64、32N↑ | 8N↓ + 32N向上以来第一次8N向下过程中 + DBL_2N | 前一个8N向下是32N向上以来第一次8N向下 + 2N↓ + 8N向上以来第一次2N向下过程中 |
| 势上段上第3组 | 256N↑+JX256、128N↑+JX128、64N↑ | 16N↓ + 64N向上以来第一次16N向下过程中 + DBL_4N | 前一个16N向下是64N向上以来第一次16N向下 + 4N↓ + 16N向上以来第一次4N向下过程中 |

情形1 的 DBL 已包含小级别方向；情形2 不需要 DBL。

`CWTJ AND（势上段下三组 OR 势上段上三组）`。

**势上段上 基础限制：**

- 当前16N/32N/64N↑是锚级别向上以来第1段或第2段：直接通过；
- 第3段及以后：
  - A：当前向上之前最近一段同级别向上的段末 `SUM_DEV` > 再前一段同级别向上的段末 `SUM_DEV`；
  - B：当前向上之前最近一段同级别向下的完整过程最低 `low` > 再前一段同级别向下的完整过程最低 `low`；
  - 两段同级别向上、两段同级别向下都在锚级别向上之后；
  - 严格大于，相等不通过。
- 第2组用 32N↑/32N↓、锚128N；第3组用 64N↑/64N↓、锚256N。
- 参考段、`SUM_DEV`、`low` 不可用 → 数据不足，选股不通过并标注原因。



### 财务条件（选股必须；单股技术面分析不计算）

最终关系是 **且**：

```
技术条件（势上段下三组 OR 势上段上向下笔三组，任一）
AND
CWTJ = 财务条件1 AND 财务条件2
```

财务条件1：

- 最近 3 季 TTM 扣非均 > 1 亿元；
- 每季环比上涨；
- 三个环比增速满足 `g1>=5`、`g2>=3`、`g3>=3`、`g1+g2+g3>=15`；
- 本季 TTM 为近 8 季最高。

财务条件2：

- 最近 3 季单季扣非同比均 >=10%；
- 同比公式：`(本期 - 去年同季) / |去年同季| × 100`；
- 负基数按 |前值| 计算，只表示“变化倍数”，不等于收益率；前值为 0 时不可定义。

---

## 2. 数据从哪来

| 数据 | 来源 | 说明 |
|---|---|---|
| 日线 | 通达信 `vipdoc/*/lday/*.day` | 沪深北，本地读取，无需联网 |
| 复权 | 通达信 `T0002/hq_cache/gbbq` | 本地前复权 |
| 财务 | 通达信专业财务包 `gpcwYYYYMMDD.zip` | 233=单季扣非（元），309=滚动近四季 TTM 扣非（万元）；报告统一换算为亿元 |
| 双查 | 东财 DMSK 财务表 | 只做导航和校验 |
| 仲裁 | 巨潮公告原文 | 差异时使用 |

> TDX 与东财高度同值，所以只能说“同源双查一致”，不能说“两个独立源互相确认”。

---

## 3. 推荐执行顺序：先财务，后技术

由于 `技术 AND 财务` 可交换，**顺序不改变结果，只改变速度**。

推荐：

```
财务全市场筛（约 26 秒）
→ 得到 300 多只候选
→ 只对候选算技术条件（约 78 秒）
```

对比“先技术全市场扫，再算财务”的旧顺序，候选从 5,000 多只降到 300 多只，技术计算量大幅下降。

### 命令

```bash
# 1) 财务先行，生成候选
python scripts/tdx_financial_screen_all.py \
  --cache reports/tdx_financial_cache \
  --out-dir reports/fin_screen_all

# 2) 默认：最新行情算技术（推荐）
python scripts/realtime_scan.py \
  --tdx-root D:\app\new_tdx64 \
  --symbols-file reports/fin_screen_all/candidates.txt \
  --out-dir reports/realtime

# 3) 收盘后/回测：必须显式指定截止日
python scripts/tdx_local_scan.py \
  --tdx-root D:\app\new_tdx64 \
  --symbols-file reports/fin_screen_all/candidates.txt \
  --as-of 20261201 \
  --out-dir reports/tdx_financial_first

# 4) 通达信 vs 东财，差异走巨潮（可选）
python scripts/validate_financial_sources.py \
  --financial-json reports/tdx_financial_first/scan_condition.json \
  --out-dir reports/fin_validation
```

### 只做技术扫描

```bash
python scripts/tdx_local_scan.py \
  --tdx-root D:\app\new_tdx64 \
  --out-dir reports/scan_all_a_tdx
```

### 单只股票分析

```bash
python analyze.py 600519
```

---

## 4. 速度与质量

| 步骤 | 实测 |
|---|---|
| 财务全市场 5,581 只 | 约 26 秒 |
| 财务候选 | 345 只 |
| 候选技术扫描 | 约 78 秒 |
| 财务先行总耗时 | 约 104 秒 |
| 旧顺序（先全A技术，再财务） | 约 240 秒 |
| 旧在线逐只全A | 数小时，且大量限流失败 |

结论：

- 相对旧在线逐只路径，是数量级提升；
- 相对旧本地全A路径，约 2 倍多；
- **不能把“所有指标都快 100 倍”当成已实现的事实**，文档只写实测数字。

质量方面：

- 向量化财务筛选与逐只计算对 224 只结果完全一致；
- 通达信 vs 东财按**全部期次**严格 0.1%：
  - 财务候选 345 只中 320 只一致、25 只有差异；
  - 最终 224 只中 **203 只全部期次一致、21 只有差异**；
- 差异股仍需巨潮目标报告仲裁，未完成前不冒充通过。
- 说明：TTM 比 8 个报告期，单季比 7 个报告期，不是只比最新一期。

---

## 5. 输出

| 文件 | 内容 |
|---|---|
| `scan_condition.csv` | 选股结果 |
| `scan_condition.json` | 含方向、DBL、财务明细 |
| `scan_condition.md` | 人读摘要 |
| `financial_candidates.json` | 财务候选及 g1/g2/g3/g4 |
| `candidates.txt` | 技术扫描输入 |

---

## 6. 边界

1. 通达信本地数据要**先刷新**；不刷新就是旧数据。
2. 财务数据来自通达信专业财务包，不是交易所原文。
3. TDX 与东财可能同链同值，双查不等于独立验证。
4. 巨潮仲裁只对差异股做，且必须锚定目标报告期。
5. 不评分、不预测收益、不构成投资建议。

---

## 7. 代码地图

```
tas/                核心计算
scripts/tdx_*.py    通达信本地扫描 / 财务筛选
scripts/validate_financial_sources.py  双查 + 巨潮
定义/               口径定义
tests/              离线测试
reports/            运行输出
```

长历史补齐（只补数据不足股票）：

```bash
python scripts/prefetch_long_history.py --from-scan
```

补完后重跑选股；实时循环只读 `reports/long_history/` 缓存，不在主循环联网拉长历史。

若数据开始时 64N/128N/256N 已经向上、没有看到“由下转上”的前一根，则以首个有效向上根作为本轮向上起点，不判“锚点缺失”；这解决上市即首段向上的股票。

## 远端同步（只读/分阶段）

```bash
python scripts/remote_status.py        # 本地 HEAD/工作区 vs Gitee 发布清单
python scripts/remote_pull.py          # 只拉变化到 reports/sync_staging，不改工作树
```

不自动覆盖本地；远端更新先到 staging，审查后再人工同步。发布仍走 `scripts/publish_gitee.py`。只读状态/拉取与发布均优先用 `GITEE_TOKEN` 或本地 `credential_file` 的私人令牌认证（`Authorization: Bearer`，不打印、不写入 URL），仅凭据未配置时才匿名；凭据路径缺失/无效会明确报错而非静默匿名，401/403/429 按认证方式给出可操作错误。自动收尾用 `python scripts/finalize_task.py --kind fix --scope <范围> --note "<改动说明>"`：依次清理、重写 `文件索引.md`、自动登记改动、发版提交、推送 Gitee 回读校验并再次清理；无凭据用 `--no-push`。`realtime_scan.md` 已停止生成；自动维护的 Markdown 只有 `文件索引.md`。

## 自动安全对齐

```bash
python scripts/session_start.py        # 补齐缺失本地基线 + 远端检查 + 版本校验
python scripts/session_start.py --auto # 仅在远端是本地后代、工作区干净时 fast-forward
```

`safe_apply` 应用后跑完整门禁；失败自动回滚到旧 HEAD。不自动合并分叉，不自动 force。新终端首次会自动从云端封存归档重建基线；同环境手工恢复用 `python scripts/bootstrap_baseline.py restore`，详见 `docs/基线重建.md`。零 Python 新机（Windows x64 + PowerShell）：`powershell -ExecutionPolicy Bypass -File setup.ps1` 会自动准备私有便携 Python/pip、从 Gitee 逐文件校验安装、装依赖到可写运行时、恢复云端基线并跑离线自检；详细参数和新机提醒见 `docs/零Python安装.md`。
## 云端外部源选股

本地默认不变；仅无本地 TDX 时用：

```bash
pip install -e ".[cloud]"   # 可选：手工安装；常用入口在新终端首次会自动装到可写目录
python scripts/cloud_select.py --out-dir reports/cloud_real
```
东财 DMSK 财务 + 腾讯长历史（失败回退 Baostock）；不碰本地 TDX。云端同样生成 HTML、`cloud_scan.csv`、完整 JSON，按与本地相同的财务展示口径和排序输出；文件位于 `reports/cloud_real/`。
