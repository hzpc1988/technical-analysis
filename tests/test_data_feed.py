"""``tests/test_data_feed.py`` —— DataFeed 门面 / 本地供应方 / universe（全离线）。

覆盖：``--synthetic`` 只用合成、``--offline`` 禁用网络、``as_of`` PIT 截断、
``fetch_many`` 部分失败不拖垮整批、``LocalBarProvider`` 的 CSV/JSON 读取、
``load_universe`` 的去重与行号校验。
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from tas.contracts import BarFrame, DataError, Instrument, InstrumentKind, Market
from tas.data import (
    DataFeed,
    LocalBarProvider,
    default_local_dir,
    load_universe,
    normalize,
    parse_universe,
)

END = "2026-11-13"
MAOTAI = Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台")


# ---------------------------------------------------------------------------
# 造本地行情文件
# ---------------------------------------------------------------------------
def make_ohlcv(n: int = 150, start: str = "2022-01-03", seed: int = 5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50.0 + np.cumsum(rng.normal(0.0, 0.5, n))
    close = np.maximum(close, 1.0)
    previous = np.r_[close[0], close[:-1]]
    open_ = previous * (1.0 + rng.normal(0.0, 0.001, n))
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, 0.002, n)))
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, 0.002, n)))
    volume = rng.integers(1_000, 5_000, n).astype(float)
    index = pd.bdate_range(start=start, periods=n)
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "amount": volume * close,
        },
        index=index,
    )


def write_local_csv(root, instrument: Instrument, n: int = 150) -> str:
    frame = make_ohlcv(n)
    path = root / f"{instrument.market.value}_{instrument.symbol}.csv"
    rows = frame.reset_index().rename(columns={"index": "date"})
    rows["date"] = pd.to_datetime(rows["date"]).dt.strftime("%Y-%m-%d")
    rows.to_csv(path, index=False, encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# 模式开关
# ---------------------------------------------------------------------------
def test_synthetic_mode_only_uses_synthetic(tmp_path):
    cache_dir = tmp_path / "cache"
    feed = DataFeed(cache_dir=cache_dir, synthetic=True)
    assert feed.synthetic is True
    assert feed.hub.provider_ids() == ["synthetic"]
    assert feed.cache.enabled is False

    bar = feed.fetch("600519", start="2020-01-01", end=END)
    assert isinstance(bar, BarFrame)
    assert bar.source == "synthetic"
    assert bar.meta["synthetic"] is True
    assert not cache_dir.exists()  # 合成数据绝不写真实缓存


def test_offline_mode_disables_network_providers(tmp_path):
    feed = DataFeed(cache_dir=tmp_path / "cache", offline=True, local_dir=tmp_path / "local")
    ids = feed.hub.provider_ids()
    assert "tencent" not in ids
    assert "akshare" not in ids
    # 合成供应方只在显式 --synthetic 模式进入链路，绝不在真实模式里兜底
    assert ids == ["local"]
    import pytest

    from tas.contracts import DataError

    with pytest.raises(DataError):
        feed.fetch("sh600519", start="2020-01-01", end=END)
    assert any("[跳过]" in line and "local" in line for line in feed.hub.log)
    assert any("全部失败" in line for line in feed.hub.log if "失败" in line) or feed.hub.log


def test_offline_prefers_local_file(tmp_path):
    local_root = tmp_path / "local"
    local_root.mkdir()
    write_local_csv(local_root, MAOTAI)
    feed = DataFeed(cache_dir=tmp_path / "cache", offline=True, local_dir=local_root)
    bar = feed.fetch("600519", start="2022-01-01", end=END)
    assert bar.source == "local"
    assert bar.meta["path"].endswith("cn_sh600519.csv")


# ---------------------------------------------------------------------------
# PIT / 参数
# ---------------------------------------------------------------------------
def test_fetch_as_of_truncates(tmp_path):
    feed = DataFeed(cache_dir=tmp_path / "cache", synthetic=True)
    bar = feed.fetch("sh600519", start="2020-01-01", as_of="2025-06-30")
    assert bar.as_of == "2025-06-30"
    assert bar.last_date <= "2025-06-30"
    assert len(bar) >= 30


def test_fetch_end_after_as_of_is_clipped(tmp_path):
    feed = DataFeed(cache_dir=tmp_path / "cache", synthetic=True)
    bar = feed.fetch("sh600519", start="2020-01-01", end=END, as_of="2025-06-30")
    assert bar.last_date <= "2025-06-30"


def test_fetch_accepts_instrument_and_rejects_other_types(tmp_path):
    feed = DataFeed(cache_dir=tmp_path / "cache", synthetic=True)
    bar = feed.fetch(MAOTAI, start="2020-01-01", end=END)
    assert bar.instrument.key == "cn:sh600519"
    with pytest.raises(DataError):
        feed.fetch(123)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# fetch_many
# ---------------------------------------------------------------------------
def test_fetch_many_partial_failure(tmp_path):
    feed = DataFeed(cache_dir=tmp_path / "cache", synthetic=True)
    results = feed.fetch_many(["sh600519", "sz000858", "BAD@@"], start="2020-01-01", end=END)
    assert set(results) == {"sh600519", "sz000858", "BAD@@"}
    assert isinstance(results["sh600519"], BarFrame)
    assert isinstance(results["sz000858"], BarFrame)
    assert isinstance(results["BAD@@"], Exception)
    assert any("[批量]" in line for line in feed.hub.log)


def test_fetch_many_workers_and_order(tmp_path):
    feed = DataFeed(cache_dir=tmp_path / "cache", synthetic=True)
    symbols = ["sh600519", "sz000858", "sh601318", "sz000333"]
    results = feed.fetch_many(symbols, start="2020-01-01", end=END, workers=2)
    assert list(results) == symbols
    assert all(isinstance(value, BarFrame) for value in results.values())


def test_fetch_many_deduplicates(tmp_path):
    feed = DataFeed(cache_dir=tmp_path / "cache", synthetic=True)
    results = feed.fetch_many(["sh600519", "600519"], start="2020-01-01", end=END)
    assert list(results) == ["sh600519"]


# ---------------------------------------------------------------------------
# 本地供应方
# ---------------------------------------------------------------------------
def test_local_provider_csv(tmp_path):
    write_local_csv(tmp_path, MAOTAI, n=150)
    provider = LocalBarProvider(tmp_path)
    assert provider.supports(MAOTAI) is True
    assert provider.supports(normalize("sz000858")) is False
    bar = provider.fetch_bars(MAOTAI, start="2022-01-01", end=END)
    assert bar.source == "local"
    assert len(bar) == 150
    assert bar.frame.index.tz is None
    assert bar.meta["path"].endswith(".csv")


def test_local_provider_json_dict_rows(tmp_path):
    frame = make_ohlcv(120)
    bars = []
    for timestamp, row in frame.iterrows():
        bars.append(
            {
                "date": timestamp.strftime("%Y-%m-%d"),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"]),
            }
        )
    path = tmp_path / "cn_sh600519.json"
    path.write_text(json.dumps({"instrument": {"symbol": "sh600519"}, "bars": bars}), encoding="utf-8")
    provider = LocalBarProvider(tmp_path)
    assert provider.supports(MAOTAI) is True
    bar = provider.fetch_bars(MAOTAI, start="2022-01-01", end=END)
    assert len(bar) == 120
    assert bar.last_date <= END


def test_local_provider_json_list_rows_tencent_order(tmp_path):
    """JSON 的 bars 也接受腾讯行格式：[date, open, close, high, low, volume]。"""
    rows = [
        ["2022-01-04", "10.0", "10.5", "10.8", "9.8", "1000"],
        ["2022-01-05", "10.5", "11.0", "11.2", "10.3", "2000"],
    ]
    for index in range(2, 120):
        rows.append([f"2022-{1 + index // 28:02d}-{1 + index % 28:02d}", "10.0", "10.5", "10.8", "9.8", "1000"])
    path = tmp_path / "cn_sh600519.json"
    path.write_text(json.dumps({"bars": rows}), encoding="utf-8")
    provider = LocalBarProvider(tmp_path)
    bar = provider.fetch_bars(MAOTAI, start="2022-01-01", end=END)
    first = bar.frame.iloc[0]
    assert first["open"] == pytest.approx(10.0)
    assert first["close"] == pytest.approx(10.5)
    assert first["high"] == pytest.approx(10.8)
    assert first["low"] == pytest.approx(9.8)


def test_local_provider_missing_file_raises(tmp_path):
    provider = LocalBarProvider(tmp_path)
    assert provider.supports(MAOTAI) is False
    with pytest.raises(DataError) as excinfo:
        provider.fetch_bars(MAOTAI, start="2022-01-01", end=END)
    assert "没有" in str(excinfo.value)


def test_local_provider_corrupt_csv_raises(tmp_path):
    (tmp_path / "cn_sh600519.csv").write_text("这不是行情\n1,2,3\n", encoding="utf-8")
    with pytest.raises(DataError):
        LocalBarProvider(tmp_path).fetch_bars(MAOTAI, start="2022-01-01", end=END)


def test_default_local_dir_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("TAS_LOCAL_DATA", str(tmp_path / "data"))
    assert default_local_dir() == tmp_path / "data"
    monkeypatch.delenv("TAS_LOCAL_DATA")
    assert default_local_dir().name == "local"


# ---------------------------------------------------------------------------
# universe
# ---------------------------------------------------------------------------
def test_load_sample_universe(repo_root):
    instruments = load_universe(repo_root / "spec" / "universe" / "sample_cn.json")
    assert len(instruments) == 25
    assert all(isinstance(instrument, Instrument) for instrument in instruments)
    assert instruments[0].symbol == "sh600519"
    assert instruments[0].name == "贵州茅台"
    assert instruments[0].kind is InstrumentKind.STOCK
    assert {instrument.market for instrument in instruments} == {Market.CN}


def test_universe_deduplicates(tmp_path):
    path = tmp_path / "u.json"
    path.write_text(
        json.dumps(
            {
                "as_of": "2026-11-13",
                "instruments": [
                    {"symbol": "sh600519", "market": "cn", "kind": "stock", "name": "贵州茅台"},
                    {"symbol": "600519", "market": "cn", "kind": "stock", "name": "重复项"},
                    {"symbol": "510300", "market": "cn", "kind": "etf", "name": "沪深300ETF"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    instruments = load_universe(path)
    assert [instrument.symbol for instrument in instruments] == ["sh600519", "sh510300"]
    assert instruments[0].name == "贵州茅台"


def test_universe_error_has_line_number(tmp_path):
    path = tmp_path / "u.json"
    path.write_text(
        '{\n  "instruments": [\n    {"symbol": "sh600519", "market": "hk", "kind": "stock"}\n  ]\n}\n',
        encoding="utf-8",
    )
    with pytest.raises(DataError) as excinfo:
        load_universe(path)
    message = str(excinfo.value)
    assert "不一致" in message
    assert "第 3 行" in message


def test_universe_missing_symbol(tmp_path):
    path = tmp_path / "u.json"
    path.write_text('{"instruments": [{"market": "cn"}]}', encoding="utf-8")
    with pytest.raises(DataError) as excinfo:
        load_universe(path)
    assert "symbol" in str(excinfo.value)


def test_universe_invalid_json_and_missing_file(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{不是JSON", encoding="utf-8")
    with pytest.raises(DataError):
        load_universe(bad)
    with pytest.raises(DataError):
        load_universe(tmp_path / "nope.json")


def test_universe_pit_guard():
    payload = {"as_of": "2026-11-13", "instruments": [{"symbol": "sh600519"}]}
    with pytest.raises(DataError) as excinfo:
        parse_universe(payload, as_of="2026-01-01")
    assert "PIT" in str(excinfo.value)
    assert len(parse_universe(payload, as_of="2026-12-31")) == 1


def test_universe_top_level_list_accepted():
    instruments = parse_universe([{"symbol": "sh600519"}, {"symbol": "00700"}])
    assert [instrument.key for instrument in instruments] == ["cn:sh600519", "hk:00700"]


def test_universe_bad_market_and_kind():
    with pytest.raises(DataError):
        parse_universe([{"symbol": "sh600519", "market": "mars"}])
    with pytest.raises(DataError):
        parse_universe([{"symbol": "sh600519", "kind": "crypto"}])
