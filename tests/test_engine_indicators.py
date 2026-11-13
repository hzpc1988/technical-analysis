"""indicators.ma 与 resample.to_bars：窗口口径与合成规则。

全部离线、确定性、无打印。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tas.engine.indicators import ma
from tas.engine.resample import to_bars


# ---------------------------------------------------------------------------
# ma
# ---------------------------------------------------------------------------
def test_ma_scalar_window():
    """不足 N 根为 NaN，第 N 根起才是窗口均值。"""
    x = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    out = ma(x, 3)
    assert np.isnan(out[:2]).all()
    assert np.allclose(out[2:], [2.0, 3.0, 4.0])


def test_ma_sample_insufficient_is_nan():
    """样本不足不拿已有样本凑值（通达信口径）。"""
    x = np.arange(5, dtype=float)
    out = ma(x, 10)
    assert np.isnan(out).all()


def test_ma_n_zero_negative_all_nan():
    x = np.arange(10, dtype=float)
    for n in (0, -1, -5):
        assert np.isnan(ma(x, n)).all()


def test_ma_array_n_per_position():
    """n 为数组时逐位置取各自的窗口。"""
    x = np.arange(10, dtype=float)
    n = np.array([1, 2, 3, 4, 5, 6, 6, 6, 6, 6])
    out = ma(x, n)
    for i in range(x.size):
        k = int(n[i])
        if i + 1 < k:
            assert np.isnan(out[i])
        else:
            assert out[i] == pytest.approx(x[i + 1 - k: i + 1].mean())


def test_ma_array_n_with_nan_or_nonpositive():
    """数组里的 NaN / 0 / 负数 → 该位置 NaN。"""
    x = np.arange(6, dtype=float)
    n = np.array([2, np.nan, 0, 3, 2, 4])
    out = ma(x, n)
    assert np.isnan(out[0])
    assert np.isnan(out[1])
    assert np.isnan(out[2])
    assert out[3] == pytest.approx(x[1:4].mean())
    assert out[4] == pytest.approx(x[3:5].mean())
    assert out[5] == pytest.approx(x[2:6].mean())


def test_ma_accepts_series_index_list():
    x = [10.0, 20.0, 30.0, 40.0]
    expected = np.array([np.nan, 15.0, 25.0, 35.0])
    assert np.allclose(ma(x, 2), expected, equal_nan=True)
    assert np.allclose(ma(pd.Series(x), 2), expected, equal_nan=True)
    assert np.allclose(ma(pd.Index(x), 2), expected, equal_nan=True)
    assert np.allclose(ma(pd.Series(x, index=pd.bdate_range("2020-01-01", periods=4)), 2),
                       expected, equal_nan=True)


def test_ma_negative_prices_work():
    x = np.array([-3.0, -2.0, -1.0, 0.0])
    out = ma(x, 2)
    assert np.allclose(out[1:], [-2.5, -1.5, -0.5])


def test_ma_nan_propagates_inside_window_only():
    x = np.array([1.0, np.nan, 3.0, 4.0, 5.0])
    out = ma(x, 2)
    assert np.isnan(out[0])
    assert np.isnan(out[1])
    assert np.isnan(out[2])
    assert out[3] == pytest.approx(3.5)
    assert out[4] == pytest.approx(4.5)


def test_ma_floor_non_integer_n_like_baseline():
    """非整数 n 向下取整（基线行为原样保留）。"""
    x = np.arange(6, dtype=float)
    assert np.allclose(ma(x, 2.9), ma(x, 2), equal_nan=True)


# ---------------------------------------------------------------------------
# to_bars
# ---------------------------------------------------------------------------
def _bars(n: int = 7) -> pd.DataFrame:
    idx = pd.bdate_range("2020-01-01", periods=n)
    return pd.DataFrame(
        {
            "open": [10.0 + i for i in range(n)],
            "high": [11.0 + i for i in range(n)],
            "low": [9.0 + i for i in range(n)],
            "close": [10.5 + i for i in range(n)],
            "volume": [100.0 + i for i in range(n)],
            "amount": [1000.0 + 10 * i for i in range(n)],
        },
        index=idx,
    )


def test_to_bars_ohlcv_aggregation():
    df = _bars(6)
    out = to_bars(df, 2)
    assert len(out) == 3
    assert list(out.columns) == ["open", "high", "low", "close", "volume", "amount"]
    # 第一组：0、1 两根
    assert out["open"].iloc[0] == pytest.approx(df["open"].iloc[0])
    assert out["high"].iloc[0] == pytest.approx(df["high"].iloc[0:2].max())
    assert out["low"].iloc[0] == pytest.approx(df["low"].iloc[0:2].min())
    assert out["close"].iloc[0] == pytest.approx(df["close"].iloc[1])
    assert out["volume"].iloc[0] == pytest.approx(df["volume"].iloc[0:2].sum())
    assert out["amount"].iloc[0] == pytest.approx(df["amount"].iloc[0:2].sum())
    # 时间取组内第一根
    assert out.index[0] == df.index[0]
    assert out.index[1] == df.index[2]
    assert out.index[2] == df.index[4]


def test_to_bars_drops_tail_remnant():
    """末尾不足一组的根丢弃（与基线一致）。"""
    out = to_bars(_bars(7), 3)
    assert len(out) == 2
    assert out.index[-1] == _bars(7).index[3]


def test_to_bars_n1_is_copy():
    df = _bars(5)
    out = to_bars(df, 1)
    assert out is not df
    pd.testing.assert_frame_equal(out, df)


def test_to_bars_n_less_than_one_raises():
    for n in (0, -2):
        with pytest.raises(ValueError):
            to_bars(_bars(5), n)


def test_to_bars_keeps_attrs():
    df = _bars(4)
    df.attrs["symbol"] = "sh600519"
    out = to_bars(df, 2)
    assert out.attrs["symbol"] == "sh600519"
    assert "resample" in out.attrs


def test_to_bars_more_than_rows_is_empty():
    out = to_bars(_bars(3), 5)
    assert len(out) == 0
    assert list(out.columns) == ["open", "high", "low", "close", "volume", "amount"]


def test_to_bars_without_optional_columns():
    df = _bars(4)[["open", "high", "low", "close"]]
    out = to_bars(df, 2)
    assert "volume" not in out.columns
    assert "amount" not in out.columns
    assert len(out) == 2
