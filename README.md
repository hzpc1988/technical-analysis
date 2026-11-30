# 技术面 + 财务约束选股（TAS）

一句话：**用通达信本地日线和财务数据，先在财务上筛掉大多数股票，再对剩下的股票算技术条件。**  
只做计算和筛选，不预测收益，不构成投资建议。

---

## 1. 这个仓库能做什么

### 技术条件（三组任一命中）

| 组 | 势 | 段 | 背离 |
|---|---|---|---|
| 第1组 | 64N 向上 | 16N 向下 | `DBL_4N` 当根成立 |
| 第2组 | 128N 向上 | 32N 向下 | `DBL_8N` 当根成立 |
| 第3组 | 256N 向上 | 64N 向下 | `DBL_16N` 当根成立 |

三组始终都算；任一组命中即可。

### 财务条件（可选约束）

最终关系是 **且**：

```
技术条件（三组任一）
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
| 财务 | 通达信专业财务包 `gpcwYYYYMMDD.zip` | 233=单季扣非，309=TTM 扣非（万元） |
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

# 2) 只对候选算技术
python scripts/tdx_local_scan.py \
  --tdx-root D:\app\new_tdx64 \
  --symbols-file reports/fin_screen_all/candidates.txt \
  --out-dir reports/tdx_financial_first

# 3) 通达信 vs 东财，差异走巨潮（可选）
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
- 通达信 vs 东财严格 0.1%：218 只一致，6 只待巨潮；
- 6 只因缺少目标报告期，尚未完成巨潮仲裁，不冒充通过。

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
