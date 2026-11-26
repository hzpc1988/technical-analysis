# Data API —— 数据层实现契约（给施工方）

> 目标：把“取数”做成**可替换的供应方组合**，而不是写死某个库。
> 技术面 v1 只要求 `BARS` 能力；但基本面/资金面/基金档案的协议已在
> `tas/contracts/capabilities.py` 冻结，数据层必须让它们**接得上**。

## 0. 总原则

1. **PIT（Point-in-Time）**：`as_of` 之后的数据不得返回；`BarFrame(as_of=...)` 会强校验。
2. **可降级、可解释**：多供应方按 `priority`（小优先）回退；每次回退与失败记录在 `hub.log`，
   报告“数据源与降级”段必须能如实展示。
3. **不许假装**：能力不可用抛 `CapabilityNotAvailable`；行数不足抛 `DataError`。
4. **确定性缓存**：缓存键必须包含 `instrument/adjust/start/end/as_of`；同一键两次取数返回同一对象。
5. **默认零重依赖**：默认数据源用**标准库 urllib**（腾讯行情），不强制 akshare；
   akshare 只作为可选供应方（`akshare` extra），没装不影响主链路。
6. 离线可用：测试与 `--offline/--synthetic` 模式不得联网。

## 1. `tas/data/normalize.py`

```python
def detect_market(symbol: str) -> tuple[Market, InstrumentKind, str]
def normalize(symbol: str, kind: InstrumentKind | None = None, name: str = "") -> Instrument
```

- 输入写法：`600519` / `sh600519` / `000001` / `sz399006` / `510300` / `159915` /
  `00700` / `0700.HK` / `AAPL` / `BRK.B` / `^IXIC` / `sh000001` / `RB0`；
- 输出：市场 + 品种 + **带交易所前缀的规范化代码**（A 股个股/ETF 用 `sh/sz/bj` 前缀，
  指数保留 `sh/sz`；港股 `00700`；美股原样；全球指数 `^` 开头）；
- 不能识别时抛 `DataError`，错误信息给出如何修正的示例；**不要猜**多义代码
  （如 `000001` 可能是平安银行 sz000001 或上证指数 sh000001 —— 按“数字 6 位无前缀默认个股”规则解释，
  文档写清楚；指数必须带前缀）。
- 纯函数，无 IO；单测覆盖 README §二 的整张代码识别表。

## 2. `tas/data/clean.py`

```python
@dataclass
class CleanReport:
    dropped_zero: int = 0
    dropped_ohlc_bad: int = 0
    dropped_leading_negative: int = 0
    notes: list[str] = field(default_factory=list)

def clean_ohlc(df: pd.DataFrame, adjust: str = "qfq") -> tuple[pd.DataFrame, CleanReport]
```

规则（移植基线 `_clean` 的已验证口径）：

1. 索引转 DatetimeIndex 去时区、排序、去重（保留最后一条）；
2. OHLC 全部数值化；**任意 OHLC 非有限或 <= 0 的根丢弃**（含指数偶发 0 值行）；
3. `high < max(open, close)` 或 `low > min(open, close)` 或 `high < low` 的矛盾根丢弃；
4. 前复权把**开头连续一段**价格压成负数时，只砍开头连续段；中途负价视为真实脏数据，整行丢弃并记录；
5. 丢弃后仍 `< 30` 根 → 抛 `DataError`；
6. 返回的 df 列只保留 OHLC(+volume/amount 若存在)，`attrs` 记录清洗统计。

## 3. `tas/data/providers/`（建议单文件 `tas/data/providers.py` 或小包，施工方自定）

### 3.1 腾讯行情（默认，纯标准库）

```python
class TencentBarProvider:
    provider_id = "tencent"
    capability = Capability.BARS
    priority = 20
    def supports(self, instrument) -> bool
    def fetch_bars(self, instrument, start, end, adjust="qfq") -> BarFrame
    def describe(self) -> dict
```

- 端点：`https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=<code>,day,<start>,<end>,<count>,<fq>`
- `fq`：`qfq` 前复权 / `hfq` 后复权 / 空 = 不复权；返回 `data.<code>.qfqday|hfqday|day`
- 单次上限约 800 根：`count=800`；需要更长历史时可分页（start/end 切片），
  v1 允许最多 800 根并在返回 `meta["limit_note"]` 里写明；
- 行格式 `[date, open, close, high, low, volume, ...]`（**注意顺序是 open, close, high, low**，必须按实际验证写；
  开工先抓一次真实响应核对字段顺序，把响应样例存到 `tests/fixtures/tencent_600519.json`）；
- 支持 A 股个股/ETF/指数（`sh/sz` 前缀）、港股 `hk00700`、美股 `usAAPL` 尽力而为；
  不支持的其他市场 → `supports()` 返回 False；
- 超时 15s、重试 2 次、`User-Agent` 必须设置；失败抛 `DataError` 并保留最后一次错误摘要。
- **测试不得联网**：解析逻辑必须与网络分离（`parse_kline(payload, instrument, adjust) -> pd.DataFrame` 纯函数），
  单测用 fixture JSON 覆盖：正常、空数据、字段顺序、缺列。

### 3.2 本地文件供应方（离线/测试/审计）

```python
class LocalBarProvider:
    provider_id = "local"
    capability = Capability.BARS
    priority = 10      # 本地优先于网络
    def __init__(self, root: str | Path)
    def supports(self, instrument) -> bool   # root 下存在 <market>_<symbol>.csv|json
    def fetch_bars(...)
```
- 支持 CSV（列：date,open,high,low,close[,volume,amount]）与 JSON（`{"instrument":..., "bars":[...]}`）；
- 用于审计复现、断网演示、把任何来源的历史落盘后重跑。

### 3.3 合成供应方（链路验证）

```python
class SyntheticBarProvider:
    provider_id = "synthetic"
    capability = Capability.BARS
    priority = 100
    def __init__(self, seed: int = 20260101, bars: int = 1200)
```
- 确定性随机游走 + 若干趋势段（保证分型笔段势四层都有翻转、8 类都能出现）；
- `fetch_bars` 返回带 `source="synthetic"` 与 `meta["synthetic"]=True` 的 BarFrame；
- 报告层必须对合成数据打横幅（由 CLI 传入 `--synthetic` 时记录在 manifest.notes）。

### 3.4 可选 akshare 供应方（不强制）

```python
class AkshareBarProvider:
    provider_id = "akshare"
    capability = Capability.BARS
    priority = 30
    # 未安装 akshare 时 supports() 返回 False，绝不 ImportError 冒到上层
```
- 复用基线 `vendor/tdx_quant/datafeed.py` 的清洗口径，但**只取数**；
- 装 `pip install .[akshare]` 后自动可用。

## 4. `tas/data/cache.py`

```python
class DiskCache:
    def __init__(self, root: str | Path, enabled: bool = True)
    def key(self, instrument, start, end, adjust, as_of) -> str
    def get(self, key) -> BarFrame | None
    def put(self, key, bar: BarFrame) -> None
    def clear(self) -> int
```
- 存储：`<root>/<key>.csv` + `<key>.json`（meta：source/adjust/as_of/instrument/rows/created_at/clean_report）；
- 读缓存坏文件 → 当作未命中并删除坏文件（不许让整个技能崩）；
- 默认根目录 `~/.cache/tas`，可用 `TAS_CACHE` 环境变量或 CLI `--cache-dir` 覆盖；
- **测试用 tmp_path**，不允许写用户目录。

## 5. `tas/data/hub.py`

```python
class ProviderHub:
    def __init__(self, cache: DiskCache | None = None): ...
    def register(self, provider) -> None           # 实现 contracts.Provider
    def providers(self, capability: Capability | None = None) -> list
    def discover_plugins(self) -> list[str]        # entry_points group "tas.providers"，loader 接收 hub
    def available(self, capability: Capability) -> bool
    def describe(self) -> dict[str, list[dict]]
    def get_bars(self, instrument, start="2018-01-01", end=None, adjust="qfq") -> BarFrame
    def get(self, capability, instrument, **kwargs):  # 预留：其它能力
        """BARS 之外的任何能力，v1 一律抛 CapabilityNotAvailable（带 hint 指向能力文档）"""
    log: list[str]                                # 降级/命中/失败记录
```
- 查缓存 → 按 capability+priority 排序的供应方链 → 第一个 `supports()` 且成功者；
- **默认链路只有真实数据源**：`local(10) → tencent(20) → akshare(30)`；
  合成供应方（synthetic）**只在 `--synthetic` 显式模式下进入链路**，绝不悄悄顶替真实数据；
- 任何一个供应方失败：记录 `hub.log`，继续下一个；全部失败抛 `DataError`（带供应商日志尾部）；
- 腾讯行情同一接口有两个入口域名（`web.ifzq.gtimg.cn` / `ifzq.gtimg.cn`），
  实测其中一个偶发 HTTP 501，供应方内部按顺序互为备用；
- `get_bars` 结果必须 `BarFrame`（含 `source=provider.provider_id`、`as_of` 截止截断）；
- **能力协商**：`available(Capability.FUNDAMENTALS)` 必须返回 False 且 `describe()` 列出“预留”。

## 6. `tas/data/feed.py`

```python
class DataFeed:
    """CLI/编排层的门面：默认装配 local + tencent +（可选）akshare；synthetic 仅显式。"""
    def __init__(self, cache_dir=None, offline=False, synthetic=False, adjust="qfq", verbose=False): ...
    hub: ProviderHub
    def fetch(self, symbol_or_instrument, start="2018-01-01", end=None, as_of=None) -> BarFrame
    def fetch_many(self, instruments, start=..., end=..., as_of=None, workers=4) -> dict[str, BarFrame | Exception]
```
- `symbol` 可为字符串（走 `normalize`）或 `Instrument`；
- `synthetic=True` 时**只用**合成供应方；`offline=True` 时禁用所有网络供应方（local 仍可用）；
  合成供应方不会因为真实数据失败而自动兜底（防止默认输出假数据）。
- `fetch_many` 用 `ThreadPoolExecutor`（默认 4）；单个失败不拖垮整批，返回异常对象并记录；
- `end/as_of` 默认 = 调用当天（`date.today()`）；测试可注入固定值。

## 7. 测试要求（data 写域内，全部离线）

- `tests/test_data_normalize.py`：README 代码识别表全覆盖 + 错误样例。
- `tests/test_data_clean.py`：0 值行 / OHLC 矛盾 / 开头负价 / 中途负价 / 行数不足。
- `tests/test_data_tencent.py`：fixture JSON 解析（正常/空/字段顺序），不发网络请求。
- `tests/test_data_cache.py`：命中、坏文件容错、key 隔离。
- `tests/test_data_hub.py`：优先级回退、supports 过滤、能力不可用抛 `CapabilityNotAvailable`、
  预留能力 `describe()` 可见。
- `tests/test_data_synthetic.py`：确定性（同 seed 同数据）、行数、四层方向不出现全常量。
- `tests/test_data_feed.py`：offline/synthetic 模式、fetch_many 部分失败、as_of 截断。


## 7. `tas/data/eastmoney.py`

```python
class EastmoneyBarProvider:
    provider_id = "eastmoney"
    priority = 15          # 显式注册时优先于腾讯；DataFeed 默认不注册
    def fetch_bars(instrument, start="2018-01-01", end=None, adjust="qfq", as_of=None) -> BarFrame

def fetch_cn_a_share_list(...) -> list[Instrument]
```

- 东方财富日线（A 股个股/ETF/指数），单次可取 2,000+ 根，无需 token；
- 全 A 列表用 clist 接口分页拉取；扫描器 `--all-a` 会缓存到 `reports/all_a_universe.txt`；
- 公开非官方接口，无 SLA；同一策略固定同一数据源/复权口径，不混用腾讯与东财 close。

