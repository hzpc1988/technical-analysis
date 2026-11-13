"""数据层测试（不依赖外网，全部用本地构造数据）。"""
import numpy as np
import pandas as pd
import pytest

from tdx_quant.datafeed import detect_market, normalize, _clean, _split_flags, _is_clean_split_ratio


# --------------------------------------------------------------------------
# 代码识别
# --------------------------------------------------------------------------
@pytest.mark.parametrize("raw,expected", [
    ("600519", ("sh600519", "A")),
    ("000001", ("sz000001", "A")),
    ("300750", ("sz300750", "A")),
    ("688981", ("sh688981", "A")),
    ("sh000001", ("sh000001", "IDX_A")),
    ("sz399006", ("sz399006", "IDX_A")),
    ("000300", ("sz000300", "A")),          # 无前缀的 6 位按个股处理，避免误判
    ("510300", ("sh510300", "ETF")),
    ("159915", ("sz159915", "ETF")),
    ("00700", ("00700", "HK")),
    ("0700.HK", ("00700", "HK")),
    ("AAPL", ("AAPL", "US")),
    ("^IXIC", ("^IXIC", "GLOBAL")),
    # 可转债：沪 110/111/113/118，深 123/127/128
    ("113050", ("sh113050", "BOND")),
    ("sh113050", ("sh113050", "BOND")),
    ("123107", ("sz123107", "BOND")),
    ("128036", ("sz128036", "BOND")),
    # 期货主力连续
    ("RB0", ("RB0", "FUT")),
    ("if0", ("IF0", "FUT")),
    ("AU0", ("AU0", "FUT")),
    ("M0", ("M0", "FUT")),
    ("TA0", ("TA0", "FUT")),
])
def test_normalize(raw, expected):
    assert normalize(raw) == expected


def test_futures_market_is_not_us():
    """字母+数字是期货，不能落到美股分支。"""
    assert detect_market("RB0") == "FUT"
    assert detect_market("IF0") == "FUT"
    assert detect_market("AAPL") == "US"
    assert detect_market("BRK.B") == "US"


def test_bond_market_is_not_stock():
    """可转债段不能落到 A 股。"""
    for c in ("110038", "111015", "113050", "118001", "123107", "127001", "128036"):
        assert detect_market(c) == "BOND", c


def test_market_detection():
    assert detect_market("^GSPC") == "GLOBAL"
    assert detect_market("BRK.B") == "US"


# --------------------------------------------------------------------------
# 数据清洗
# --------------------------------------------------------------------------
def _frame(closes, start="2020-01-01"):
    n = len(closes)
    idx = pd.bdate_range(start, periods=n)
    return pd.DataFrame({"open": closes, "high": np.array(closes) * 1.01,
                         "low": np.array(closes) * 0.99, "close": closes,
                         "volume": np.ones(n)}, index=idx)


def test_clean_drops_zero_and_negative():
    raw = _frame([10, 0, 11, -1, 12])
    d = _clean(raw)
    assert len(d) == 3 and (d["close"] > 0).all()


def test_split_ratio_snapping():
    assert _is_clean_split_ratio(0.1)
    assert _is_clean_split_ratio(0.25)
    assert _is_clean_split_ratio(1 / 3)
    assert not _is_clean_split_ratio(0.55)      # 真实的 -45%
    # ±2.5% 容差内都算拆股（隔夜波动会带来偏差）
    assert _is_clean_split_ratio(0.101) and _is_clean_split_ratio(0.0998)
    assert not _is_clean_split_ratio(0.11)      # 偏离 10%，不是拆股


def test_split_flag_detects_real_split_only():
    # 造一个 10:1 拆股
    pre = np.linspace(900, 1000, 200)
    post = np.linspace(100, 110, 200)
    c = np.concatenate([pre, post])
    flags = _split_flags(c)
    assert flags.sum() == 1 and flags[200]

    # 造一个真实的暴跌（-60% 后反弹 30%）
    crash = np.concatenate([np.linspace(100, 120, 120), np.array([48.0]), np.linspace(55, 90, 120)])
    assert _split_flags(crash).sum() == 0


# ---------------------------------------------------------------------------
# 磁盘缓存
# ---------------------------------------------------------------------------
def test_disk_cache_roundtrip(tmp_path, monkeypatch):
    """写进磁盘再读回来，行数、收盘、来源、attrs 都要一致。"""
    import tdx_quant.datafeed as D
    import pandas as pd

    monkeypatch.setattr(D, "CACHE_DIR", str(tmp_path))
    idx = pd.date_range("2024-01-01", periods=40, freq="D")
    df = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 2.0,
                       "volume": 10.0, "amount": 20.0}, index=idx)
    df.attrs["adjust"] = "qfq"
    bar = D.Bar(symbol="sh600000", name="测试", market="A", df=df,
                source="同花顺", currency="CNY")

    feed = D.DataFeed(verbose=False)
    feed._disk_put("sh600000|A|2024-01-01|2024-06-01", bar)
    got = feed._disk_get("sh600000|A|2024-01-01|2024-06-01")
    assert got is not None
    assert len(got.df) == 40
    assert float(got.df["close"].iloc[-1]) == 2.0
    assert got.source == "同花顺"          # 同花顺的源名不能变成别的
    assert got.df.attrs["adjust"] == "qfq"


def test_disk_cache_off_by_default_for_missing(tmp_path, monkeypatch):
    """没有缓存文件时返回 None，不能抛异常。"""
    import tdx_quant.datafeed as D
    monkeypatch.setattr(D, "CACHE_DIR", str(tmp_path))
    feed = D.DataFeed(verbose=False)
    assert feed._disk_get("nope|A|2024-01-01|2024-06-01") is None


def test_clean_maps_chinese_futures_columns():
    """期货源用中文列名，_clean 要能翻成标准 OHLCV。"""
    raw = pd.DataFrame({
        "日期": ["2024-01-02", "2024-01-03"],
        "开盘价": [3000, 3010], "最高价": [3020, 3030],
        "最低价": [2990, 3000], "收盘价": [3010, 3020],
        "成交量": [1000, 1200], "持仓量": [500, 520], "动态结算价": [3005, 3015],
    })
    out = _clean(raw, adjust="none")
    assert list(out.columns)[:6] == ["open", "high", "low", "close", "volume", "amount"][:len(out.columns)]
    assert len(out) == 2
    assert float(out["close"].iloc[-1]) == 3020
    assert out.index[0].year == 2024
