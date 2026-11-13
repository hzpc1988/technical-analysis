"""``tests/test_data_synthetic.py`` —— 合成供应方：确定性 / 行数 / 四层翻转 / PIT。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tas.contracts import BarFrame, DataError, Instrument, InstrumentKind, Market
from tas.data import SyntheticBarProvider

MAOTAI = Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台")
END = "2026-11-13"


def layer_directions(close: np.ndarray, n: int) -> np.ndarray:
    """按 README 定义复算某一层方向（F=MA(n), M=MA(2n), S=MA(4n)）。

    只用于校验“四层都会翻转”，不依赖 engine 实现（数据层测试保持自包含）。
    """
    series = pd.Series(close, dtype=float)
    fast = series.rolling(n).mean()
    middle = series.rolling(2 * n).mean()
    slow = series.rolling(4 * n).mean()
    b = fast - slow
    c = middle - slow
    raw = np.where((b > 0) & (c > 0), 1, np.where((b < 0) & (c < 0), -1, 0))
    directions = np.zeros_like(raw)
    last = 0
    for index, value in enumerate(raw):
        if value != 0:
            last = int(value)
        directions[index] = last
    return directions


def test_deterministic_same_seed():
    first = SyntheticBarProvider(seed=20260101, bars=300).fetch_bars(MAOTAI, start="2018-01-01", end=END)
    second = SyntheticBarProvider(seed=20260101, bars=300).fetch_bars(MAOTAI, start="2018-01-01", end=END)
    pd.testing.assert_frame_equal(first.frame, second.frame, check_freq=False)
    assert first.meta["seed"] == second.meta["seed"] == 20260101
    assert first.first_date == second.first_date


def test_different_seed_differs():
    first = SyntheticBarProvider(seed=1, bars=300).fetch_bars(MAOTAI, start="2018-01-01", end=END)
    second = SyntheticBarProvider(seed=2, bars=300).fetch_bars(MAOTAI, start="2018-01-01", end=END)
    assert not np.allclose(first.close, second.close)


def test_rows_and_metadata():
    provider = SyntheticBarProvider(seed=7, bars=160)
    bar = provider.fetch_bars(MAOTAI, start="2018-01-01", end=END)
    assert isinstance(bar, BarFrame)
    assert len(bar) == 160
    assert bar.source == "synthetic"
    assert bar.meta["synthetic"] is True
    assert bar.meta["seed"] == 7
    assert bar.as_of == END
    assert bar.last_date == END
    assert bar.frame.attrs["clean_report"]["dropped_zero"] == 0


def test_four_layers_flip():
    """至少覆盖分型/笔/段/势四层都会翻转（方向不出现全常量）。"""
    provider = SyntheticBarProvider(seed=20260101, bars=1200)
    bar = provider.fetch_bars(MAOTAI, start="2018-01-01", end=END)
    close = bar.close
    for n, layer in ((1, "分型"), (4, "笔"), (16, "段"), (64, "势")):
        directions = layer_directions(close, n)
        values = set(int(value) for value in directions)
        assert 1 in values, f"{layer}层（p={n}）从未向上"
        assert -1 in values, f"{layer}层（p={n}）从未向下"
        assert len(values) > 1


def test_pit_as_of_truncation():
    provider = SyntheticBarProvider(seed=11, bars=400)
    bar = provider.fetch_bars(MAOTAI, start="2018-01-01", as_of="2026-06-30")
    assert bar.as_of == "2026-06-30"
    assert bar.last_date <= "2026-06-30"
    assert len(bar) >= 30


def test_start_end_filtering():
    provider = SyntheticBarProvider(seed=11, bars=400)
    full = provider.fetch_bars(MAOTAI, start="1990-01-01", end=END)
    start = full.frame.index[100].strftime("%Y-%m-%d")
    sliced = provider.fetch_bars(MAOTAI, start=start, end=END)
    assert sliced.first_date == start
    assert len(sliced) == len(full) - 100


def test_supports_any_instrument(instruments):
    provider = SyntheticBarProvider()
    for instrument in instruments:
        assert provider.supports(instrument) is True
    assert provider.supports("sh600519") is False  # type: ignore[arg-type]


def test_describe_marks_synthetic():
    descriptor = SyntheticBarProvider(seed=3, bars=99).describe()
    assert descriptor["provider_id"] == "synthetic"
    assert descriptor["synthetic"] is True
    assert descriptor["seed"] == 3
    assert descriptor["bars"] == 99
    assert descriptor["priority"] == 100
    assert "合成" in descriptor["note"]


def test_invalid_bars_count():
    with pytest.raises(DataError):
        SyntheticBarProvider(bars=10)


def test_short_window_raises():
    provider = SyntheticBarProvider(seed=1, bars=120)
    with pytest.raises(DataError):
        # 请求窗口里只有 10 根交易日
        provider.fetch_bars(MAOTAI, start="2026-10-30", end=END)
