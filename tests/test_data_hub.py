"""``tests/test_data_hub.py`` —— 供应方中枢：优先级降级 / 能力协商 / 缓存 / 插件 / 线程安全。"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import numpy as np
import pandas as pd
import pytest

from tas.contracts import (
    BarFrame,
    Capability,
    CapabilityNotAvailable,
    DataError,
    Instrument,
    InstrumentKind,
    Market,
)
from tas.data import DiskCache, ProviderHub


def make_frame(n: int = 120, end: str = "2026-11-13", base: float = 100.0) -> pd.DataFrame:
    index = pd.bdate_range(end=pd.Timestamp(end), periods=n)
    # pandas 在 end 落在周末时可能返回 n-1 根；补齐到精确 n 根，避免日期相关假失败。
    if len(index) < n:
        index = pd.bdate_range(end=pd.Timestamp(end), periods=n + (n - len(index)))[-n:]
    index.name = "date"
    close = base + np.arange(n, dtype=float)
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.full(n, 1000.0),
        },
        index=index,
    )


MAOTAI = Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台")
START, END = "2025-01-01", "2026-11-13"


class FakeBarProvider:
    """可配置的假行情供应方（supports/fail/数据都可控）。"""

    capability = Capability.BARS

    def __init__(
        self,
        provider_id: str = "fake",
        priority: int = 50,
        supports_result: bool = True,
        fail: Exception | None = None,
        frame: pd.DataFrame | None = None,
        note: str = "",
    ) -> None:
        self.provider_id = provider_id
        self.priority = priority
        self.supports_result = supports_result
        self.fail = fail
        self.frame = frame if frame is not None else make_frame()
        self.note = note
        self.calls = 0
        self._lock = threading.Lock()

    def supports(self, instrument: Instrument) -> bool:
        return self.supports_result

    def describe(self):
        return {
            "provider_id": self.provider_id,
            "capability": self.capability.value,
            "priority": self.priority,
            "note": self.note,
        }

    def fetch_bars(self, instrument: Instrument, start: str, end: str, adjust: str = "qfq") -> BarFrame:
        with self._lock:
            self.calls += 1
        if self.fail is not None:
            raise self.fail
        return BarFrame(
            instrument=instrument,
            frame=self.frame.copy(),
            source=self.provider_id,
            adjust=adjust,
            as_of="",
            meta={"fake": True},
        )


# ---------------------------------------------------------------------------
# 降级链
# ---------------------------------------------------------------------------
def test_priority_fallback_records_log():
    hub = ProviderHub()
    hub.register(FakeBarProvider("bad", priority=1, fail=DataError("模拟网络失败")))
    hub.register(FakeBarProvider("good", priority=2))
    bar = hub.get_bars(MAOTAI, start=START, end=END)
    assert bar.source == "good"
    assert bar.as_of == END
    assert any("[降级]" in line and "bad" in line for line in hub.log)
    assert any("[命中]" in line and "good" in line for line in hub.log)


def test_smaller_priority_wins():
    hub = ProviderHub()
    hub.register(FakeBarProvider("later", priority=20))
    hub.register(FakeBarProvider("first", priority=10))
    assert hub.get_bars(MAOTAI, start=START, end=END).source == "first"


def test_supports_filter_skips_provider():
    hub = ProviderHub()
    skipped = FakeBarProvider("skipped", priority=1, supports_result=False)
    used = FakeBarProvider("used", priority=2)
    hub.register(skipped)
    hub.register(used)
    bar = hub.get_bars(MAOTAI, start=START, end=END)
    assert bar.source == "used"
    assert skipped.calls == 0
    assert any("[跳过]" in line and "skipped" in line for line in hub.log)


def test_all_providers_fail_raises_dataerror_with_summary():
    hub = ProviderHub()
    hub.register(FakeBarProvider("alpha", priority=1, fail=DataError("alpha 挂了")))
    hub.register(FakeBarProvider("beta", priority=2, fail=RuntimeError("beta 也挂了")))
    with pytest.raises(DataError) as excinfo:
        hub.get_bars(MAOTAI, start=START, end=END)
    message = str(excinfo.value)
    assert "alpha" in message and "beta" in message
    assert "均失败" in message
    assert "尝试记录" in message


def test_no_providers_raises_dataerror():
    hub = ProviderHub()
    with pytest.raises(DataError) as excinfo:
        hub.get_bars(MAOTAI, start=START, end=END)
    assert "没有注册任何行情供应方" in str(excinfo.value)


def test_start_after_end_raises():
    hub = ProviderHub()
    hub.register(FakeBarProvider())
    with pytest.raises(DataError):
        hub.get_bars(MAOTAI, start="2026-01-01", end="2025-01-01")


# ---------------------------------------------------------------------------
# 能力协商
# ---------------------------------------------------------------------------
def test_capability_not_available_for_reserved():
    hub = ProviderHub()
    hub.register(FakeBarProvider())
    for capability in Capability:
        if capability is Capability.BARS:
            continue
        with pytest.raises(CapabilityNotAvailable) as excinfo:
            hub.get(capability, MAOTAI)
        assert excinfo.value.capability == capability.value
        assert excinfo.value.hint
        assert "capabilities.py" in excinfo.value.hint
    with pytest.raises(CapabilityNotAvailable):
        hub.get("fundamentals", MAOTAI)  # 字符串也接受


def test_get_bars_capability_delegates():
    hub = ProviderHub()
    hub.register(FakeBarProvider())
    bar = hub.get(Capability.BARS, MAOTAI, start=START, end=END)
    assert isinstance(bar, BarFrame)


def test_available_flags():
    hub = ProviderHub()
    assert hub.available(Capability.BARS) is False
    for capability in Capability:
        assert hub.available(capability) is False
    hub.register(FakeBarProvider())
    assert hub.available(Capability.BARS) is True
    for capability in Capability:
        if capability is not Capability.BARS:
            assert hub.available(capability) is False


def test_describe_lists_all_capabilities_with_reason():
    hub = ProviderHub()
    hub.register(FakeBarProvider("good", priority=2))
    hub.register(FakeBarProvider("off", priority=3, supports_result=False, note="当前环境未安装依赖"))
    description = hub.describe()
    assert set(description) == {capability.value for capability in Capability}
    entry_keys = {"provider_id", "priority", "available", "reason"}
    for capability_value, rows in description.items():
        assert isinstance(rows, list) and rows, capability_value
        for row in rows:
            assert set(row) == entry_keys, (capability_value, row)

    bars_rows = description["bars"]
    by_id = {row["provider_id"]: row for row in bars_rows}
    assert by_id["good"]["available"] is True
    assert by_id["good"]["reason"] == ""
    assert by_id["off"]["available"] is False
    assert "未安装依赖" in by_id["off"]["reason"]
    assert [row["priority"] for row in bars_rows] == sorted(row["priority"] for row in bars_rows)

    reserved = description["fundamentals"]
    assert len(reserved) == 1
    assert reserved[0]["available"] is False
    assert "预留" in reserved[0]["reason"]
    for capability_value, rows in description.items():
        if capability_value != "bars":
            assert all(row["available"] is False for row in rows)
            assert all(row["reason"] for row in rows)


def test_register_validation():
    hub = ProviderHub()
    with pytest.raises(DataError):
        hub.register(object())
    bad_capability = FakeBarProvider()
    bad_capability.capability = "not-a-capability"
    with pytest.raises(DataError):
        hub.register(bad_capability)
    no_fetch = FakeBarProvider()
    no_fetch.fetch_bars = None  # type: ignore[assignment]
    with pytest.raises(DataError):
        hub.register(no_fetch)
    no_priority = FakeBarProvider()
    del no_priority.priority
    with pytest.raises(DataError) as excinfo:
        hub.register(no_priority)
    assert "priority" in str(excinfo.value)


def test_register_replaces_same_provider_id():
    hub = ProviderHub()
    hub.register(FakeBarProvider("dup", priority=10))
    hub.register(FakeBarProvider("dup", priority=20))
    assert hub.provider_ids() == ["dup"]
    assert hub.providers()[0].priority == 20


def test_providers_returns_snapshot():
    hub = ProviderHub()
    hub.register(FakeBarProvider("p", priority=1))
    snapshot = hub.providers()
    snapshot.clear()
    assert hub.provider_ids() == ["p"]


# ---------------------------------------------------------------------------
# 缓存
# ---------------------------------------------------------------------------
def test_cache_hit_returns_same_object_and_skips_provider(tmp_path):
    provider = FakeBarProvider()
    hub = ProviderHub(cache=DiskCache(tmp_path / "cache"))
    hub.register(provider)
    first = hub.get_bars(MAOTAI, start=START, end=END)
    second = hub.get_bars(MAOTAI, start=START, end=END)
    assert provider.calls == 1
    assert second is first
    assert any("[缓存]" in line for line in hub.log)


def test_disk_cache_hit_across_hub_instances(tmp_path):
    root = tmp_path / "cache"
    provider = FakeBarProvider()
    hub = ProviderHub(cache=DiskCache(root))
    hub.register(provider)
    hub.get_bars(MAOTAI, start=START, end=END)
    assert provider.calls == 1

    fresh_provider = FakeBarProvider()
    fresh_hub = ProviderHub(cache=DiskCache(root))
    fresh_hub.register(fresh_provider)
    bar = fresh_hub.get_bars(MAOTAI, start=START, end=END)
    assert fresh_provider.calls == 0
    assert bar.source == "fake"
    assert any("磁盘命中" in line for line in fresh_hub.log)


def test_cache_key_changes_with_as_of(tmp_path):
    provider = FakeBarProvider(frame=make_frame(n=240))
    hub = ProviderHub(cache=DiskCache(tmp_path / "cache"))
    hub.register(provider)
    hub.get_bars(MAOTAI, start=START, end=END, as_of="2026-08-31")
    hub.get_bars(MAOTAI, start=START, end=END, as_of="2026-09-30")
    assert provider.calls == 2


def test_synthetic_result_not_persisted_to_disk(tmp_path):
    """降级兜底的合成数据不得写进磁盘缓存，否则下次会假装成真实行情。"""

    class SyntheticLikeProvider(FakeBarProvider):
        def fetch_bars(self, instrument, start, end, adjust="qfq"):
            bar = super().fetch_bars(instrument, start, end, adjust)
            bar.meta["synthetic"] = True
            return bar

    root = tmp_path / "cache"
    hub = ProviderHub(cache=DiskCache(root))
    hub.register(SyntheticLikeProvider("fake-synth", priority=100))
    bar = hub.get_bars(MAOTAI, start=START, end=END)
    assert bar.meta["synthetic"] is True
    assert not list(root.glob("*.csv"))

    provider2 = SyntheticLikeProvider("fake-synth", priority=100)
    hub2 = ProviderHub(cache=DiskCache(root))
    hub2.register(provider2)
    hub2.get_bars(MAOTAI, start=START, end=END)
    assert provider2.calls == 1  # 没有磁盘命中，必须真的再取一次


# ---------------------------------------------------------------------------
# PIT
# ---------------------------------------------------------------------------
def test_as_of_truncates_result():
    provider = FakeBarProvider(frame=make_frame(n=240, end="2026-11-13"))
    hub = ProviderHub()
    hub.register(provider)
    bar = hub.get_bars(MAOTAI, start="2024-01-01", end=END, as_of="2026-06-30")
    assert bar.as_of == "2026-06-30"
    assert bar.last_date <= "2026-06-30"
    assert len(bar) >= 30


def test_future_as_of_clipped_to_today():
    provider = FakeBarProvider(frame=make_frame(n=120, end=date.today().isoformat()))
    hub = ProviderHub()
    hub.register(provider)
    bar = hub.get_bars(MAOTAI, start="2025-01-01", end="2099-01-01")
    assert bar.as_of == date.today().isoformat()
    assert bar.last_date <= date.today().isoformat()


def test_pit_truncation_too_few_bars_falls_back():
    good = FakeBarProvider("good", priority=2, frame=make_frame(n=120, end="2020-01-10"))
    # 第一条返回的数据全在 as_of 之后，截断后不足 30 根 → 必须降级。
    future_frame = make_frame(n=120, end="2026-11-13")
    stale = FakeBarProvider("stale", priority=1, frame=future_frame)
    hub = ProviderHub()
    hub.register(stale)
    hub.register(good)
    bar = hub.get_bars(MAOTAI, start="2020-01-01", end=END, as_of="2020-01-10")
    assert bar.source == "good"
    assert any("[降级]" in line and "stale" in line for line in hub.log)


# ---------------------------------------------------------------------------
# 插件发现
# ---------------------------------------------------------------------------
class FakeEntryPoint:
    def __init__(self, name, loader=None, error=None):
        self.name = name
        self._loader = loader
        self._error = error

    def load(self):
        if self._error is not None:
            raise self._error
        return self._loader


def test_discover_plugins(monkeypatch):
    def loader(hub):
        hub.register(FakeBarProvider("plugin", priority=5))

    broken = FakeEntryPoint("broken", error=RuntimeError("插件坏了"))
    monkeypatch.setattr(
        "tas.data.hub.importlib.metadata.entry_points",
        lambda group=None, **kwargs: [FakeEntryPoint("demo", loader), broken],
    )
    hub = ProviderHub()
    found = hub.discover_plugins()
    assert found == ["plugin"]
    assert "plugin" in hub.provider_ids()
    assert any("broken" in line and "加载失败" in line for line in hub.log)
    # 只扫描一次
    assert hub.discover_plugins() == []


# ---------------------------------------------------------------------------
# 线程安全
# ---------------------------------------------------------------------------
def test_thread_safety_concurrent_distinct_instruments(tmp_path):
    provider = FakeBarProvider()
    hub = ProviderHub(cache=DiskCache(tmp_path / "cache"))
    hub.register(provider)
    instruments = [
        Instrument(f"sh6000{index:02d}", Market.CN, InstrumentKind.STOCK, f"测试{index}") for index in range(8)
    ]
    with ThreadPoolExecutor(max_workers=8) as pool:
        bars = list(pool.map(lambda ins: hub.get_bars(ins, start=START, end=END), instruments))
    assert len(bars) == 8
    assert all(isinstance(bar, BarFrame) for bar in bars)
    assert all(bar.instrument.key.startswith("cn:sh6000") for bar in bars)
    assert len(hub.log) >= 8


def test_thread_safety_same_key(tmp_path):
    provider = FakeBarProvider()
    hub = ProviderHub(cache=DiskCache(tmp_path / "cache"))
    hub.register(provider)
    errors = []

    def task():
        try:
            return hub.get_bars(MAOTAI, start=START, end=END)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        bars = list(pool.map(lambda _: task(), range(8)))
    assert not errors
    assert all(isinstance(bar, BarFrame) for bar in bars)
    assert provider.calls >= 1  # 并发下允许重复取数，但不得出错
    assert len(hub.log) >= 8
