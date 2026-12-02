# AGENTS.md（AI 开工须知）

## 先看这里

这个仓库做 **A 股技术条件 + 财务约束筛选**，只做计算，不预测收益，不构成投资建议。

推荐顺序：**先财务，后技术**。财务条件筛掉大多数股票，技术只对候选计算。

## 用户怎么说，就怎么跑

| 用户说 | 做什么 |
|---|---|
| 单只代码/名称 | `python analyze.py 600519` |
| 全 A 技术扫描 | `python scripts/tdx_local_scan.py --tdx-root D:\app\new_tdx64 --out-dir reports/scan_all_a_tdx` |
| 全 A 财务+技术 | 先 `python scripts/tdx_financial_screen_all.py`，再 `tdx_local_scan.py --symbols-file reports/fin_screen_all/candidates.txt` |
| 通达信 vs 东财校验 | `python scripts/validate_financial_sources.py --financial-json ...` |
| 条件解释 | 先看 `定义/三个技术条件口径.md` 和本页 |

## 口径

### 技术条件

三组任一命中；原来六个基础条件不变，只改 DBL：

- 第1组：64N 上 + JX_64N、32N 上 + JX_32N、16N 下；
  - 4N 向下：当根 DBL_4N + 当根 1N 向下 + 当根 DBL_1N；
  - 4N 向上：当前向上笔之前最近向下笔的最后一根 K 线 DBL_4N + 当根 1N 向下。
- 第2组：128N 上 + JX_128N、64N 上 + JX_64N、32N 下；
  - 8N 向下：当根 DBL_8N + 当根 2N 向下 + 当根 DBL_2N；
  - 8N 向上：当前向上笔之前最近向下笔的最后一根 K 线 DBL_8N + 当根 2N 向下。
- 第3组：256N 上 + JX_256N、128N 上 + JX_128N、64N 下；
  - 16N 向下：当根 DBL_16N + 当根 4N 向下 + 当根 DBL_4N；
  - 16N 向上：当前向上笔之前最近向下笔的最后一根 K 线 DBL_16N + 当根 4N 向下。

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
3. 代码改动要升版本，发布走 `scripts/versionctl.py` / `auto_release.py`；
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
