"""``tests/test_data_cache.py`` —— 确定性磁盘缓存（只写 tmp_path，绝不写用户目录）。"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from tas.contracts import BarFrame, Instrument, InstrumentKind, Market
from tas.data import DiskCache, cache_key, default_cache_dir


def make_bar(
    frame: pd.DataFrame,
    symbol: str = "sh600519",
    adjust: str = "qfq",
    as_of: str = "2026-11-13",
) -> BarFrame:
    instrument = Instrument(symbol, Market.CN, InstrumentKind.STOCK, "贵州茅台")
    return BarFrame(
        instrument=instrument,
        frame=frame,
        source="tencent",
        adjust=adjust,
        as_of=as_of,
        meta={"provider": "tencent", "note": "缓存往返测试"},
    )


@pytest.fixture()
def cache(tmp_path) -> DiskCache:
    return DiskCache(tmp_path / "cache")


@pytest.fixture()
def bar(synthetic_df) -> BarFrame:
    return make_bar(synthetic_df.iloc[-300:].copy())


def test_put_get_roundtrip(cache, bar):
    key = cache.key(bar.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    assert cache.get(key) is None
    cache.put(key, bar)
    assert (cache.root / f"{key}.csv").is_file()
    assert (cache.root / f"{key}.json").is_file()

    cached = cache.get(key)
    assert cached is not None
    assert isinstance(cached, BarFrame)
    assert cached.instrument.key == bar.instrument.key
    assert cached.instrument.name == "贵州茅台"
    assert cached.source == "tencent"
    assert cached.adjust == "qfq"
    assert cached.as_of == "2026-11-13"
    assert len(cached) == len(bar)
    pd.testing.assert_frame_equal(cached.frame, bar.frame, check_freq=False, check_names=False)
    meta_file = json.loads((cache.root / f"{key}.json").read_text(encoding="utf-8"))
    assert meta_file["rows"] == len(bar)
    assert meta_file["clean_report"] is not None
    assert meta_file["created_at"]
    assert cached.frame.attrs["cache"]["key"] == key


def test_hit_is_deterministic(cache, bar):
    key = cache.key(bar.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    cache.put(key, bar)
    first = cache.get(key)
    second = cache.get(key)
    pd.testing.assert_frame_equal(first.frame, second.frame, check_freq=False, check_names=False)


def test_key_includes_all_five_dimensions():
    instrument = Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台")
    base = cache_key(instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    variants = [
        cache_key(instrument, "2021-01-01", "2026-11-13", "qfq", "2026-11-13"),
        cache_key(instrument, "2020-01-01", "2026-11-12", "qfq", "2026-11-13"),
        cache_key(instrument, "2020-01-01", "2026-11-13", "hfq", "2026-11-13"),
        cache_key(instrument, "2020-01-01", "2026-11-13", "qfq", "2026-06-30"),
        cache_key(Instrument("sz000858", Market.CN, InstrumentKind.STOCK), "2020-01-01", "2026-11-13", "qfq", "2026-11-13"),
    ]
    assert len({base, *variants}) == 1 + len(variants)
    assert cache_key(instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13") == base


def test_bad_csv_tolerated_and_removed(cache, bar):
    key = cache.key(bar.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    cache.put(key, bar)
    (cache.root / f"{key}.csv").write_text("这不是CSV\x00\x01", encoding="utf-8")
    assert cache.get(key) is None
    assert not (cache.root / f"{key}.csv").exists()
    assert not (cache.root / f"{key}.json").exists()


def test_bad_meta_json_tolerated_and_removed(cache, bar):
    key = cache.key(bar.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    cache.put(key, bar)
    (cache.root / f"{key}.json").write_text("{坏掉的JSON", encoding="utf-8")
    assert cache.get(key) is None
    assert not (cache.root / f"{key}.csv").exists()
    assert not (cache.root / f"{key}.json").exists()


def test_half_cache_tolerated_and_removed(cache, bar):
    key = cache.key(bar.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    cache.put(key, bar)
    (cache.root / f"{key}.json").unlink()
    assert cache.get(key) is None
    assert not (cache.root / f"{key}.csv").exists()


def test_bad_instrument_meta_tolerated(cache, bar):
    key = cache.key(bar.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    cache.put(key, bar)
    meta_path = cache.root / f"{key}.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["instrument"] = {"symbol": ""}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    assert cache.get(key) is None


def test_clear_removes_all_entries(cache, synthetic_df, bar):
    second = make_bar(synthetic_df.iloc[-200:].copy(), symbol="sz000858")
    key1 = cache.key(bar.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    key2 = cache.key(second.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    cache.put(key1, bar)
    cache.put(key2, second)
    assert cache.clear() == 2
    assert cache.get(key1) is None
    assert cache.get(key2) is None
    assert cache.clear() == 0


def test_disabled_cache_does_not_write(tmp_path, bar):
    cache = DiskCache(tmp_path / "cache", enabled=False)
    key = cache.key(bar.instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    cache.put(key, bar)
    assert cache.get(key) is None
    assert cache.clear() == 0
    assert not (tmp_path / "cache").exists()


def test_default_cache_dir_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("TAS_CACHE", str(tmp_path / "custom"))
    assert default_cache_dir() == tmp_path / "custom"
    cache = DiskCache()
    assert cache.root == tmp_path / "custom"
    # 构造缓存对象本身不创建目录、不写用户目录
    assert not (tmp_path / "custom").exists()
    monkeypatch.delenv("TAS_CACHE")
    fallback = default_cache_dir()
    assert fallback.name == "tas"
    assert fallback.parent.name == ".cache"


def test_key_is_filename_safe(tmp_path, synthetic_df):
    cache = DiskCache(tmp_path / "cache")
    global_instrument = Instrument("^IXIC", Market.GLOBAL, InstrumentKind.INDEX, "纳斯达克")
    key = cache.key(global_instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
    assert "/" not in key and "\\" not in key and "^" not in key and ":" not in key
    us_instrument = Instrument("BRK.B", Market.US, InstrumentKind.STOCK, "伯克希尔")
    assert "." not in cache.key(us_instrument, "2020-01-01", "2026-11-13", "qfq", "2026-11-13")
