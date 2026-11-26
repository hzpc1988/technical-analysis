"""数据层（L1）：可替换的供应方组合 + PIT 缓存 + 统一取数门面。

对外只有一条主链路：

    symbol ──normalize──▶ Instrument ──DataFeed.fetch / ProviderHub.get_bars──▶ BarFrame
                                              │
                                              ├─ DiskCache（键含 instrument/adjust/start/end/as_of）
                                              └─ 供应方链（priority 升序 + supports 过滤 + 逐级降级）
                                                 local(10) → tencent(20) → akshare(30)（synthetic 仅在显式 --synthetic 模式）

能力协商：v1 只实现 ``Capability.BARS``；基本面/资金面/基金档案/指数成分/宏观/一致预期/新闻
的协议已在 :mod:`tas.contracts.capabilities` 冻结，``ProviderHub.available()`` 对它们返回
``False``、``describe()`` 如实列出「预留」，``get()`` 抛 :class:`CapabilityNotAvailable`。

线程安全：``ProviderHub`` / ``DiskCache`` 均可被 ``ThreadPoolExecutor`` 并发调用。
"""
from __future__ import annotations

from .cache import (
    DEFAULT_CACHE_ENV,
    DiskCache,
    cache_key,
    default_cache_dir,
)
from .clean import MIN_BARS, CleanReport, clean_ohlc
from .feed import DEFAULT_LOCAL_ENV, DataFeed, default_local_dir
from .hub import ENTRY_POINT_GROUP, ProviderHub
from .normalize import (
    CODE_HELP,
    as_date_str,
    detect_market,
    normalize,
    normalize_adjust,
)
from .eastmoney import EastmoneyBarProvider, fetch_cn_a_share_list
from .providers import (
    TENCENT_ENDPOINT,
    TENCENT_ENDPOINTS,
    TENCENT_MAX_BARS,
    AkshareBarProvider,
    LocalBarProvider,
    SyntheticBarProvider,
    TencentBarProvider,
    parse_kline,
    tencent_code,
)

__all__ = [
    # eastmoney
    "EastmoneyBarProvider",
    "fetch_cn_a_share_list",
    # normalize
    "normalize",
    "detect_market",
    "normalize_adjust",
    "as_date_str",
    "CODE_HELP",
    # clean
    "clean_ohlc",
    "CleanReport",
    "MIN_BARS",
    # providers
    "TencentBarProvider",
    "parse_kline",
    "tencent_code",
    "TENCENT_ENDPOINT",
    "TENCENT_ENDPOINTS",
    "TENCENT_MAX_BARS",
    "LocalBarProvider",
    "SyntheticBarProvider",
    "AkshareBarProvider",
    # cache
    "DiskCache",
    "cache_key",
    "default_cache_dir",
    "DEFAULT_CACHE_ENV",
    # hub
    "ProviderHub",
    "ENTRY_POINT_GROUP",
    # feed
    "DataFeed",
    "default_local_dir",
    "DEFAULT_LOCAL_ENV",
]
