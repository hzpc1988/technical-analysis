"""东方财富数据源测试：纯解析/映射，不联网。"""
from __future__ import annotations

import pytest

from tas.contracts import Instrument, InstrumentKind, Market, DataError
from tas.data.eastmoney import eastmoney_secid, parse_a_share_list, parse_kline


def _inst(symbol="sh600519"):
    return Instrument(symbol, Market.CN, InstrumentKind.STOCK, "贵州茅台")


def test_secid_mapping():
    assert eastmoney_secid(_inst("sh600519")) == "1.600519"
    assert eastmoney_secid(_inst("sz000001")) == "0.000001"
    assert eastmoney_secid(_inst("bj430047")) == "0.430047"
    with pytest.raises(DataError):
        eastmoney_secid(Instrument("AAPL", Market.US, InstrumentKind.STOCK))


def test_parse_kline():
    payload = {"data": {"klines": [
        "2026-11-24,10.0,10.2,10.3,9.9,123456,7,1.0,2.0,0.2,0.9",
        "2026-11-25,10.2,10.4,10.5,10.1,234567,8,1.1,2.1,0.2,0.9",
    ]}}
    frame = parse_kline(payload, _inst())
    assert list(frame.columns) == ["open", "high", "low", "close", "volume"]
    assert len(frame) == 2
    assert frame.iloc[-1]["close"] == 10.4
    assert frame.index[0].date().isoformat() == "2026-11-24"


def test_parse_kline_empty_raises():
    with pytest.raises(DataError):
        parse_kline({"data": {"klines": []}}, _inst())


def test_parse_a_share_list():
    payload = {"data": {"diff": [
        {"f12": "600519", "f13": "1", "f14": "贵州茅台"},
        {"f12": "000001", "f13": "0", "f14": "平安银行"},
        {"bad": "row"},
    ]}}
    items = parse_a_share_list(payload)
    assert [item.symbol for item in items] == ["sh600519", "sz000001"]
    assert items[0].name == "贵州茅台"
    assert all(item.kind is InstrumentKind.STOCK for item in items)
