# 技术面分析技能（TAS）

> 分型 / 笔 / 段 / 势 · 9 组均线组 · 方向 · 8 类区间 · 离差 · 段级力度比较 ·
> 背离（甲方公式基准，双向） · 均线多头（甲方 JX 条件） · 单文件 HTML 报告。
>
> 只做甲方要求的三个技术条件。
> **只做指标计算与读数，不预测收益，不构成投资建议。**

## 一、安装

```bash
python -m pip install -e .        # Python >= 3.10，需要 numpy + pandas
python -m tas selftest            # 离线自检：注册表 + 合成数据全链路 + 报告
```

## 二、代码识别（不猜）

| 输入 | 解析 |
|---|---|
| `600519` / `sh600519` | A 股个股（无前缀自动补 sh/sz/bj） |
| `sh000001` | A 股指数（**必须带前缀**）；`000001` 会被当个股 |
| `510300` / `159915` | ETF |
| `00700` / `0700.HK` | 港股 |
| `AAPL` / `BRK.B` | 美股 |
| `^IXIC` | 全球指数 |
| `茅台` / `沪深300` / `hs300` | 内置别名（离线可用） |
| 其它中文名 | 联网查腾讯 suggest，命中多个列候选，**不猜** |

## 三、命令

```bash
python analyze.py 600519                          # 单标的终端摘要
python analyze.py 茅台 --html reports/贵州茅台_技术面.html
python analyze.py 600519 --synthetic              # 合成数据验证链路（报告标注合成）
python analyze.py 600519 sh000001                 # 批量读数
python scripts/scan_condition.py --symbols 600519 601318 --out-dir reports/scan  # 条件1：三组任一命中
python scripts/scan_condition.py --universe a_share.txt --limit 100              # 指定股票池
python scripts/scan_condition.py --all-a --limit 100 --source eastmoney --workers 4  # 东方财富全A列表+长历史
python scripts/scan_condition.py --all-a --out-dir reports/scan_all_a                  # 全A（在线，耗时长）
python scripts/prefetch_bars.py --all-a --source eastmoney --out-dir reports/tas_local_bars  # 先落本地
python scripts/scan_condition.py --all-a --local-data reports/tas_local_bars --workers 4  # 本地快速扫描
python analyze.py 600519 --offline                # 只用缓存
python analyze.py 600519 --group-set 2倍组 --start 2018-01-01   # 主组=第2组；三组仍都算
```

退出码：0 成功；1 运行失败；2 用法错误。

## 四、输出

终端摘要（示例结构）：

```
标的      : sh600519  品种 个股  市场 A股
数据截止    : 2026-11-24
四层方向    : 分型 向下 | 笔 向上 | 段 向上 | 势 向下
共振      : 分歧（与势同向 2/4）
均线多头    : JX_32N
背离      : 底背离 无；顶背离 TOP_2N（共 1 档）
力度要点    : 段 状态 极强 · 同向比 12.01 · 动量 增强；势 状态 弱 · 同向比 0.74 · 动量 增强
```

HTML 报告段落：页头 → 结论摘要 → 技术面总览 → 均线读数 → 均线多头条件 →
四级方向与离差 → 力度比较 → 力度比较 · 背离 → 最近 8 类区间 → 证据与降级 → 运行清单 → 口径免责。

## 五、三个技术条件（只做这些）

1. **均线组方向及力度**：每只股票同时算三组（第1组=默认/标准组，第2组=2倍组，第3组=4倍组），每组 分型/笔/段/势；方向、8 类、离差、段级力度；
2. **背离**：底背离严格对应甲方通达信公式；顶背离为镜像扩展；补偿求和、NaN 掩码、O(n) 窗口、事件/质量标记；
3. **均线多头及空头**：甲方 JX 条件（32N/64N/128N/256N）的显式区间状态机；空头镜像扩展。

## 六、目录

> 逐文件的中文功能说明见 [`文件索引.md`](文件索引.md)（自动生成，`--check` 校验）。


```
analyze.py              单标的/多标的入口
tas/contracts/          数据/指标契约（FROZEN）
tas/data/               代码解析、清洗、供应方、缓存、门面
tas/engine/             均线、分型笔段势、方向、离差、力度、背离、均线多头
tas/dimensions/         维度协议 + 技术面维度 + planned 预留维度
tas/report/             单文件 HTML / 终端摘要 / 可注册段落
tas/validation/         离线验证：事件研究
tas/skill/              触发词路由、标的解析
spec/                   技术面/力度规格
定义/                   权威口径（基础 v10 单列 + 三个技术条件统一一份）
scripts/                版本管理、发布、验证、监控
tests/                  离线测试
```

## 七、测试

```bash
python -m pytest tests -q
python scripts/check_integrity.py
python scripts/versionctl.py verify --full
```

## 八、边界

- 腾讯行情单次约 800 根；CLI 分析时会自动向前补 1~2 段历史（约 1,600 根）以满足第 3 组「势」（需 1,024 根）；仍不足才降级标注；
- 全 A/长历史可用东方财富源：`--source eastmoney`，单次可取 2,000+ 根，无需 token；首次拉全 A 列表约 5,400 只；
- 全 A 列表会缓存在 `reports/all_a_universe.txt`；更新用 `--refresh-universe`（建议每天收盘后刷新，新股/退市才会进/出）；
- 想快：先用 `prefetch_bars.py` 落本地，再用 `--local-data` 扫描；条件扫描走快速路径，不跑完整报告。
- 均线多头 JX_256N 需 1024 根慢线，数据不足标 `insufficient`；三组分析已自动补历史。
- 分钟级周期不在当前数据能力内；
- 不构成投资建议。
