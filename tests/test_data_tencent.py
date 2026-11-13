"""``tests/test_data_tencent.py`` —— 腾讯行情解析与供应方（**不发任何网络请求**）。

解析测试用 ``tests/fixtures/tencent_600519.json``：2026-11-13 实抓的真实响应冻结
（300 根前复权日线，``data.sh600519.qfqday``，行格式 ``[date, open, close, high, low, volume]``）。
``fetch_bars`` 的测试用 ``monkeypatch`` 替换 HTTP 层，返回同一份 fixture 字节。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tas.contracts import BarFrame, DataError, Instrument, InstrumentKind, Market
from tas.data import (
    TENCENT_ENDPOINT,
    TENCENT_MAX_BARS,
    TencentBarProvider,
    normalize,
    parse_kline,
    tencent_code,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "tencent_600519.json"


@pytest.fixture(scope="module")
def payload() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture()
def maotai() -> Instrument:
    return Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台")


# ---------------------------------------------------------------------------
# 纯函数 parse_kline
# ---------------------------------------------------------------------------
def test_fixture_is_real_tencent_payload(payload):
    """冻结样例必须是真实响应结构：code=0 + data.<code>.qfqday。"""
    assert payload["code"] == 0
    assert payload["msg"] == ""
    assert "sh600519" in payload["data"]
    rows = payload["data"]["sh600519"]["qfqday"]
    assert len(rows) == 300
    assert rows[0][0] == "2025-08-15"
    assert rows[-1][0] == "2026-11-12"


def test_parse_kline_shape_and_field_order(payload, maotai):
    frame = parse_kline(payload, maotai, "qfq")
    assert isinstance(frame, pd.DataFrame)
    assert len(frame) == 300
    assert list(frame.columns) == ["open", "high", "low", "close", "volume"]
    assert isinstance(frame.index, pd.DatetimeIndex)
    assert frame.index.tz is None
    assert frame.index.name == "date"
    assert not frame[["open", "high", "low", "close"]].isna().any().any()

    # 真实字段顺序：[date, open, close, high, low, volume]
    first = frame.iloc[0]
    assert first["open"] == pytest.approx(1374.029)
    assert first["close"] == pytest.approx(1370.099)
    assert first["high"] == pytest.approx(1376.679)
    assert first["low"] == pytest.approx(1368.239)
    assert first["volume"] == pytest.approx(47582.0)

    # 若字段顺序被写错（把 close 当 high），这组不等式会立刻失败。
    o = frame["open"].to_numpy()
    h = frame["high"].to_numpy()
    lo = frame["low"].to_numpy()
    c = frame["close"].to_numpy()
    assert np.all(h >= np.maximum(o, c))
    assert np.all(lo <= np.minimum(o, c))
    assert np.all(h >= lo)


def test_parse_empty_rows_returns_empty_frame(maotai):
    for payload in (
        {"code": 0, "msg": "", "data": {"sh600519": {"qfqday": []}}},
        {"code": 0, "msg": "", "data": {}},
        {"code": 0, "msg": "", "data": {"sh600519": {}}},
    ):
        frame = parse_kline(payload, maotai, "qfq")
        assert isinstance(frame, pd.DataFrame)
        assert len(frame) == 0
        assert list(frame.columns) == ["open", "high", "low", "close", "volume"]


def test_parse_missing_field_row_raises(maotai):
    payload = {"code": 0, "msg": "", "data": {"sh600519": {"qfqday": [["2026-01-05", "10.0", "10.5"]]}}}
    with pytest.raises(DataError) as excinfo:
        parse_kline(payload, maotai, "qfq")
    message = str(excinfo.value)
    assert "字段不足" in message
    assert "6" in message


def test_parse_missing_data_raises(maotai):
    with pytest.raises(DataError) as excinfo:
        parse_kline({"code": -1, "msg": "param error"}, maotai, "qfq")
    assert "data" in str(excinfo.value)


def test_parse_hfq_uses_hfqday(maotai):
    payload = {
        "code": 0,
        "msg": "",
        "data": {
            "sh600519": {
                "hfqday": [["2026-01-05", "9963.578", "9980.461", "10007.024", "9884.789", "42848"]],
                "qfqday": [["2026-01-05", "1374.029", "1370.099", "1376.679", "1368.239", "47582"]],
            }
        },
    }
    frame = parse_kline(payload, maotai, "hfq")
    assert len(frame) == 1
    assert frame.iloc[0]["open"] == pytest.approx(9963.578)


def test_parse_index_falls_back_to_day_key():
    payload = {
        "code": 0,
        "msg": "",
        "data": {"sh000001": {"day": [["2026-01-05", "3658.72", "3663.71", "3669.44", "3652.28", "260160104"]]}},
    }
    index_instrument = normalize("sh000001")
    frame = parse_kline(payload, index_instrument, "qfq")
    assert len(frame) == 1
    assert frame.iloc[0]["close"] == pytest.approx(3663.71)


def test_parse_non_adjusted_uses_day_key(maotai):
    payload = {
        "code": 0,
        "msg": "",
        "data": {"sh600519": {"day": [["2026-01-05", "1404.00", "1427.95", "1431.95", "1394.00", "20492"]]}},
    }
    frame = parse_kline(payload, maotai, "none")
    assert len(frame) == 1


def test_parse_accepts_raw_bytes(payload, maotai):
    raw = FIXTURE.read_bytes()
    frame = parse_kline(raw, maotai, "qfq")
    assert len(frame) == 300


# ---------------------------------------------------------------------------
# 供应方协议
# ---------------------------------------------------------------------------
def test_tencent_code_mapping():
    assert tencent_code(normalize("sh600519")) == "sh600519"
    assert tencent_code(normalize("510300")) == "sh510300"
    assert tencent_code(normalize("00700")) == "hk00700"
    assert tencent_code(normalize("AAPL")) == "usAAPL"
    with pytest.raises(DataError):
        tencent_code(normalize("bj830799"))
    with pytest.raises(DataError):
        tencent_code(normalize("RB0"))
    with pytest.raises(DataError):
        tencent_code(normalize("^IXIC"))


def test_provider_supports_matrix():
    provider = TencentBarProvider()
    for symbol in ("sh600519", "sz000858", "510300", "159915", "sh000001", "sz399006", "00700"):
        assert provider.supports(normalize(symbol)) is True
    for symbol in ("bj830799", "RB0", "113050", "^IXIC"):
        assert provider.supports(normalize(symbol)) is False
    assert provider.supports("not-an-instrument") is False  # type: ignore[arg-type]


def test_provider_metadata():
    provider = TencentBarProvider()
    assert provider.provider_id == "tencent"
    assert provider.capability.value == "bars"
    assert provider.priority == 20
    descriptor = provider.describe()
    assert TENCENT_ENDPOINT in descriptor["endpoint"]
    assert len(descriptor["endpoint"]) >= 2  # 双域名互备（web. 偶发 501 时切 ifzq.）
    assert descriptor["max_bars_per_request"] == TENCENT_MAX_BARS


# ---------------------------------------------------------------------------
# fetch_bars：HTTP 层用 fixture 字节替换，绝不联网
# ---------------------------------------------------------------------------
def test_fetch_bars_offline_with_fixture(monkeypatch, maotai):
    raw = FIXTURE.read_bytes()
    calls = []

    def fake_http_get(url, timeout=15.0, retries=2):
        calls.append(url)
        return raw

    monkeypatch.setattr("tas.data.providers._http_get", fake_http_get)
    provider = TencentBarProvider()
    bar = provider.fetch_bars(maotai, start="2025-01-01", end="2026-11-13")
    assert isinstance(bar, BarFrame)
    assert bar.source == "tencent"
    assert bar.adjust == "qfq"
    assert bar.as_of == "2026-11-13"
    assert len(bar) == 300
    assert bar.last_date == "2026-11-12"
    assert bar.meta["rows_raw"] == 300
    assert "param=sh600519,day,2025-01-01,2026-11-13,800,qfq" in calls[0]
    assert bar.meta["clean_report"]["dropped_zero"] == 0
    assert bar.frame.index.tz is None


def test_fetch_bars_respects_pit_as_of(monkeypatch, maotai):
    monkeypatch.setattr("tas.data.providers._http_get", lambda *a, **k: FIXTURE.read_bytes())
    bar = TencentBarProvider().fetch_bars(maotai, start="2025-01-01", as_of="2026-06-30")
    assert bar.as_of == "2026-06-30"
    assert bar.last_date <= "2026-06-30"
    assert len(bar) >= 30
    # PIT 违约会让 BarFrame 构造抛 ContractError，这里能到这一步说明已截断。
    assert pd.Timestamp(bar.frame.index[-1]) <= pd.Timestamp("2026-06-30")


def test_fetch_bars_empty_response_raises(monkeypatch, maotai):
    empty = json.dumps({"code": 0, "msg": "", "data": {"sh600519": {"qfqday": []}}}).encode("utf-8")
    monkeypatch.setattr("tas.data.providers._http_get", lambda *a, **k: empty)
    with pytest.raises(DataError) as excinfo:
        TencentBarProvider().fetch_bars(maotai, start="2025-01-01", end="2026-11-13")
    assert "空数据" in str(excinfo.value)


def test_fetch_bars_insufficient_rows_raises(monkeypatch, maotai):
    rows = [["2026-01-0%d" % i, "10.0", "10.1", "10.2", "9.9", "1000"] for i in range(1, 6)]
    tiny = json.dumps({"code": 0, "msg": "", "data": {"sh600519": {"qfqday": rows}}}).encode("utf-8")
    monkeypatch.setattr("tas.data.providers._http_get", lambda *a, **k: tiny)
    with pytest.raises(DataError) as excinfo:
        TencentBarProvider().fetch_bars(maotai, start="2026-01-01", end="2026-01-31")
    assert "30" in str(excinfo.value)


def test_fetch_bars_hk_returns_unadjusted_with_note(monkeypatch):
    """腾讯港股接口只给不复权 day 序列：不假装做了前复权，meta 里如实说明。"""
    days = pd.bdate_range(end="2026-11-13", periods=60)
    rows = [[day.strftime("%Y-%m-%d"), "400.0", "401.0", "402.0", "399.0", "1000"] for day in days]
    payload = json.dumps({"code": 0, "msg": "", "data": {"hk00700": {"day": rows}}}).encode("utf-8")
    monkeypatch.setattr("tas.data.providers._http_get", lambda *a, **k: payload)
    bar = TencentBarProvider().fetch_bars(normalize("00700"), start="2026-01-01", end="2026-11-13")
    assert bar.meta["code"] == "hk00700"
    assert "不复权" in bar.meta["adjust_note"]
    assert bar.adjust == "qfq"  # adjust 字段记录请求口径，数据口径在 adjust_note 说明


def test_fetch_bars_unsupported_instrument_raises(maotai):
    provider = TencentBarProvider()
    with pytest.raises(DataError):
        provider.fetch_bars(normalize("bj830799"), start="2025-01-01", end="2026-11-13")
    with pytest.raises(DataError):
        provider.fetch_bars(maotai, start="2025-01-01", end="2026-11-13", adjust="bad-adjust")
