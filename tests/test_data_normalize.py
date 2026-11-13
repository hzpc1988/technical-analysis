"""``tests/test_data_normalize.py`` —— 代码识别与规范化（纯函数、全离线）。"""
from __future__ import annotations

import pytest

from tas.contracts import DataError, Instrument, InstrumentKind, Market
from tas.data import CODE_HELP, detect_market, normalize

#: README §二「代码识别」整张表 + API.md §1 的输入样例。
README_CODE_TABLE = [
    # A 股个股（无前缀自动补 sh/sz/bj）
    ("600519", Market.CN, InstrumentKind.STOCK, "sh600519"),
    ("sh600519", Market.CN, InstrumentKind.STOCK, "sh600519"),
    ("SH600519", Market.CN, InstrumentKind.STOCK, "sh600519"),
    ("sz000001", Market.CN, InstrumentKind.STOCK, "sz000001"),
    ("300750", Market.CN, InstrumentKind.STOCK, "sz300750"),
    ("688981", Market.CN, InstrumentKind.STOCK, "sh688981"),
    ("830799", Market.CN, InstrumentKind.STOCK, "bj830799"),
    # A 股指数（建议带前缀；399/930/950 号段无个股，无前缀也能识别）
    ("sh000001", Market.CN, InstrumentKind.INDEX, "sh000001"),
    ("sz399006", Market.CN, InstrumentKind.INDEX, "sz399006"),
    ("sh000300", Market.CN, InstrumentKind.INDEX, "sh000300"),
    # 场内 ETF
    ("510300", Market.CN, InstrumentKind.ETF, "sh510300"),
    ("159915", Market.CN, InstrumentKind.ETF, "sz159915"),
    ("sh588000", Market.CN, InstrumentKind.ETF, "sh588000"),
    # 港股
    ("00700", Market.HK, InstrumentKind.STOCK, "00700"),
    ("0700.HK", Market.HK, InstrumentKind.STOCK, "00700"),
    ("09988", Market.HK, InstrumentKind.STOCK, "09988"),
    # 美股
    ("AAPL", Market.US, InstrumentKind.STOCK, "AAPL"),
    ("BRK.B", Market.US, InstrumentKind.STOCK, "BRK.B"),
    ("msft", Market.US, InstrumentKind.STOCK, "MSFT"),
    # 全球指数
    ("^IXIC", Market.GLOBAL, InstrumentKind.INDEX, "^IXIC"),
    ("^GSPC", Market.GLOBAL, InstrumentKind.INDEX, "^GSPC"),
    ("^HSI", Market.GLOBAL, InstrumentKind.INDEX, "^HSI"),
    # 可转债
    ("113050", Market.CN, InstrumentKind.BOND, "sh113050"),
    ("123107", Market.CN, InstrumentKind.BOND, "sz123107"),
    ("128036", Market.CN, InstrumentKind.BOND, "sz128036"),
    # 期货主力连续
    ("RB0", Market.CN, InstrumentKind.FUTURES, "RB0"),
    ("IF0", Market.CN, InstrumentKind.FUTURES, "IF0"),
    ("AU0", Market.CN, InstrumentKind.FUTURES, "AU0"),
    ("M0", Market.CN, InstrumentKind.FUTURES, "M0"),
    ("TA0", Market.CN, InstrumentKind.FUTURES, "TA0"),
]


@pytest.mark.parametrize("text,market,kind,code", README_CODE_TABLE)
def test_readme_code_table(text, market, kind, code):
    """README §二 的整张代码识别表全覆盖。"""
    detected_market, detected_kind, detected_code = detect_market(text)
    assert detected_market is market
    assert detected_kind is kind
    assert detected_code == code


@pytest.mark.parametrize("text,market,kind,code", README_CODE_TABLE)
def test_normalize_readme_code_table(text, market, kind, code):
    instrument = normalize(text)
    assert isinstance(instrument, Instrument)
    assert instrument.market is market
    assert instrument.kind is kind
    assert instrument.symbol == code


def test_ambiguous_000001_defaults_to_stock():
    """000001 多义：无前缀一律按个股（平安银行），指数必须写 sh000001。"""
    stock = normalize("000001")
    assert (stock.market, stock.kind, stock.symbol) == (Market.CN, InstrumentKind.STOCK, "sz000001")
    index = normalize("sh000001")
    assert (index.market, index.kind, index.symbol) == (Market.CN, InstrumentKind.INDEX, "sh000001")


def test_lowercase_and_whitespace_are_normalized():
    assert normalize("  600519  ").symbol == "sh600519"
    assert normalize("sh600519").symbol == "sh600519"
    assert normalize("Sh600519").symbol == "sh600519"
    assert normalize("aapl").symbol == "AAPL"
    assert normalize(" 00700 ").symbol == "00700"


def test_currency_follows_market():
    assert normalize("600519").currency == "CNY"
    assert normalize("00700").currency == "HKD"
    assert normalize("AAPL").currency == "USD"
    assert normalize("^IXIC").currency == "USD"


def test_name_and_instrument_identity():
    instrument = normalize("600519", name="贵州茅台")
    assert instrument.name == "贵州茅台"
    assert instrument.key == "cn:sh600519"
    assert instrument.display == "贵州茅台(sh600519)"
    # 不给 name 时契约层用代码当名称
    assert normalize("600519").name == "sh600519"


def test_kind_override():
    instrument = normalize("600519", kind=InstrumentKind.OTHER)
    assert instrument.kind is InstrumentKind.OTHER
    # 字符串 kind 也接受
    assert normalize("510300", kind="etf").kind is InstrumentKind.ETF


def test_invalid_kind_raises_chinese_data_error():
    with pytest.raises(DataError) as excinfo:
        normalize("600519", kind="stockx")
    message = str(excinfo.value)
    assert "非法品种" in message
    assert "stock" in message


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "123", "1234567890", "sh12345", "SZ1234567", "ABC$", "600519.SH", "@@@", "^", None],
)
def test_unrecognized_symbol_raises_with_help(bad):
    with pytest.raises(DataError) as excinfo:
        detect_market(bad)
    message = str(excinfo.value)
    assert message
    # 错误信息必须给出可操作的修正示例
    assert "600519" in message
    assert "sh000001" in message


def test_help_text_documents_main_writings():
    for token in ("600519", "sh000001", "510300", "113050", "00700", "AAPL", "^IXIC", "RB0"):
        assert token in CODE_HELP
