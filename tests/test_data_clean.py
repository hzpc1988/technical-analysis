"""``tests/test_data_clean.py`` —— OHLC 清洗规则（全离线、纯函数）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tas.contracts import DataError
from tas.data import CleanReport, clean_ohlc


def make_df(n: int = 120, start: str = "2022-01-03", seed: int = 42) -> pd.DataFrame:
    """构造一段合法 OHLCV（保证 high >= max(open, close) >= min(...) >= low > 0）。"""
    rng = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(rng.normal(0.0, 1.0, n))
    close = np.maximum(close, 5.0)
    previous = np.r_[close[0], close[:-1]]
    open_ = previous * (1.0 + rng.normal(0.0, 0.001, n))
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, 0.003, n)))
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, 0.003, n)))
    volume = rng.integers(10_000, 100_000, n).astype(float)
    index = pd.bdate_range(start=start, periods=n)
    index.name = "date"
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


def test_clean_keeps_valid_frame_and_only_ohlcv_columns():
    raw = make_df()
    raw["turnover"] = 0.5  # 额外列不应出现在输出里
    frame, report = clean_ohlc(raw, adjust="qfq")
    assert isinstance(report, CleanReport)
    assert len(frame) == len(raw)
    assert list(frame.columns) == ["open", "high", "low", "close", "volume", "amount"]
    assert frame.index.is_monotonic_increasing
    assert frame.index.tz is None
    assert report.dropped_total == 0
    assert frame.attrs["clean_report"]["dropped_zero"] == 0
    assert frame.attrs["adjust"] == "qfq"


def test_zero_price_row_dropped():
    raw = make_df()
    raw.iloc[50, raw.columns.get_loc("close")] = 0.0
    frame, report = clean_ohlc(raw)
    assert report.dropped_zero == 1
    assert len(frame) == len(raw) - 1
    assert (frame[["open", "high", "low", "close"]] > 0).all().all()


def test_non_finite_price_row_dropped():
    raw = make_df()
    raw.iloc[10, raw.columns.get_loc("open")] = np.nan
    raw.iloc[11, raw.columns.get_loc("high")] = np.inf
    frame, report = clean_ohlc(raw)
    assert report.dropped_zero == 2
    assert len(frame) == len(raw) - 2


def test_ohlc_contradiction_dropped():
    raw = make_df()
    # high 小于 max(open, close)
    raw.iloc[20, raw.columns.get_loc("high")] = raw.iloc[20][["open", "close"]].min() - 1.0
    # high < low
    raw.iloc[30, raw.columns.get_loc("high")] = raw.iloc[30]["low"] - 1.0
    frame, report = clean_ohlc(raw)
    assert report.dropped_ohlc_bad == 2
    assert len(frame) == len(raw) - 2
    o = frame["open"].to_numpy()
    h = frame["high"].to_numpy()
    lo = frame["low"].to_numpy()
    c = frame["close"].to_numpy()
    assert np.all(h >= np.maximum(o, c))
    assert np.all(lo <= np.minimum(o, c))
    assert np.all(h >= lo)


def test_leading_negative_segment_trimmed_only_at_start():
    """前复权把开头压成负数：只砍开头连续段，后续数据一根不动。"""
    raw = make_df()
    price_cols = ["open", "high", "low", "close"]
    raw.loc[raw.index[:5], price_cols] = raw.loc[raw.index[:5], price_cols] * -1.0
    frame, report = clean_ohlc(raw, adjust="qfq")
    assert report.dropped_leading_negative == 5
    assert len(frame) == len(raw) - 5
    assert frame.index[0] == raw.index[5]
    assert (frame[price_cols] > 0).all().all()
    assert any("复权" in note for note in report.notes)


def test_mid_series_negative_dropped_and_noted():
    """中途负价是真实脏数据：整行丢弃并记录（不能当复权失真砍掉中间）。"""
    raw = make_df()
    raw.iloc[60, raw.columns.get_loc("close")] = -3.0
    frame, report = clean_ohlc(raw, adjust="qfq")
    assert report.dropped_leading_negative == 0
    assert report.dropped_zero == 1
    assert len(frame) == len(raw) - 1
    assert (frame["close"] > 0).all()
    assert any("中途" in note for note in report.notes)


def test_too_few_bars_after_clean_raises():
    raw = make_df(n=20)
    with pytest.raises(DataError) as excinfo:
        clean_ohlc(raw)
    message = str(excinfo.value)
    assert "20" in message and "30" in message
    assert "不足" in message


def test_clean_can_drop_below_threshold_and_raise():
    raw = make_df(n=40)
    raw.iloc[:15, [raw.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = 0.0
    with pytest.raises(DataError):
        clean_ohlc(raw)


def test_duplicate_index_keeps_last():
    raw = make_df()
    duplicated = raw.iloc[[10, 20]].copy()
    duplicated.index = [raw.index[5], raw.index[6]]
    combined = pd.concat([raw, duplicated])
    frame, _ = clean_ohlc(combined)
    assert not frame.index.duplicated().any()
    # 保留的是追加在后面的那一条（值来自第 10/20 行）
    assert frame.loc[raw.index[5], "close"] == pytest.approx(raw.iloc[10]["close"])


def test_unsorted_index_sorted():
    raw = make_df()
    shuffled = raw.sample(frac=1.0, random_state=7)
    frame, _ = clean_ohlc(shuffled)
    assert frame.index.is_monotonic_increasing
    assert len(frame) == len(raw)


def test_tz_aware_index_becomes_naive():
    raw = make_df()
    raw.index = raw.index.tz_localize("Asia/Shanghai")
    frame, _ = clean_ohlc(raw)
    assert frame.index.tz is None


def test_date_column_is_used_as_index():
    raw = make_df().reset_index()  # date 列 + RangeIndex
    assert "date" in raw.columns
    frame, _ = clean_ohlc(raw)
    assert isinstance(frame.index, pd.DatetimeIndex)
    assert "date" not in frame.columns


def test_chinese_column_names_accepted():
    raw = make_df().reset_index().rename(
        columns={
            "date": "日期",
            "open": "开盘",
            "high": "最高",
            "low": "最低",
            "close": "收盘",
            "volume": "成交量",
            "amount": "成交额",
        }
    )
    frame, _ = clean_ohlc(raw)
    assert list(frame.columns) == ["open", "high", "low", "close", "volume", "amount"]


def test_missing_required_column_raises():
    raw = make_df().drop(columns=["high"])
    with pytest.raises(DataError) as excinfo:
        clean_ohlc(raw)
    assert "缺少必要列" in str(excinfo.value)
    assert "high" in str(excinfo.value)


def test_empty_and_wrong_type_raise():
    with pytest.raises(DataError):
        clean_ohlc(pd.DataFrame())
    with pytest.raises(DataError):
        clean_ohlc([1, 2, 3])  # type: ignore[arg-type]


def test_report_as_dict_is_json_ready():
    raw = make_df()
    raw.iloc[5, raw.columns.get_loc("close")] = 0.0
    _, report = clean_ohlc(raw)
    data = report.as_dict()
    assert set(data) == {"dropped_zero", "dropped_ohlc_bad", "dropped_leading_negative", "notes"}
    assert data["dropped_zero"] == 1
    assert isinstance(data["notes"], list)
