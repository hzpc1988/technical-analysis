"""数据层 · 代码识别与规范化（纯函数，无 IO、无网络）。

规则来自 README §二「代码识别」表，并按 ``tas/data/API.md`` 的约定冻结：

- ``600519`` / ``sh600519`` → A 股个股（6 位数字无前缀时自动补 ``sh/sz/bj``）；
- ``000001`` 是多义代码：无前缀一律按**个股**解释为 ``sz000001``（平安银行），
  **指数必须带前缀**（``sh000001`` 才是上证指数），不猜；
- ``510300`` / ``159915`` → 场内 ETF；``113050`` / ``123107`` / ``128036`` → 可转债；
- ``sh000001`` / ``sz399006`` → A 股指数（建议带前缀，无前缀时仅对 399/930/950
  等**不存在个股**的号段推断为指数，避免多义猜测）；
- ``00700`` / ``0700.HK`` → 港股；``AAPL`` / ``BRK.B`` → 美股；``^IXIC`` → 全球指数；
- ``RB0`` / ``IF0`` / ``AU0`` / ``M0`` → 期货主力连续（字母 + 数字）。

规范化后的 ``Instrument.symbol`` 是供应方可直接使用的代码：
A 股个股/ETF/指数为小写交易所前缀 + 6 位数字（``sh600519`` / ``sz399006`` / ``bj830799``），
港股 5 位数字（``00700``），美股原样大写（``BRK.B``），全球指数带 ``^``，
期货/可转债沿用大写代码。
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

import pandas as pd

from ..contracts import DataError, Instrument, InstrumentKind, Market

__all__ = [
    "CODE_HELP",
    "detect_market",
    "normalize",
    "as_date_str",
    "normalize_adjust",
]

#: 识别失败时给出的修正示例（错误信息必须能指导用户改对写法）。
CODE_HELP = (
    "可用的写法示例：600519 / sh600519（A股个股，6 位数字自动补 sh/sz/bj）、"
    "sh000001 / sz399006（指数，建议带交易所前缀）、510300 / 159915（场内 ETF）、"
    "113050 / 123107（可转债）、00700 / 0700.HK（港股）、AAPL / BRK.B（美股）、"
    "^IXIC（全球指数）、RB0 / IF0（期货主力连续）"
)

_RE_A_PREFIXED = re.compile(r"^(SH|SZ|BJ)(\d{6})$")
_RE_SIX_DIGITS = re.compile(r"^\d{6}$")
_RE_HK_SUFFIX = re.compile(r"^(\d{4,5})\.HK$")
_RE_HK_FIVE = re.compile(r"^\d{5}$")
_RE_FUTURES = re.compile(r"^[A-Z]{1,2}\d{1,4}$")
_RE_GLOBAL = re.compile(r"^\^[A-Z0-9.\-]{1,12}$")
_RE_US = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")

_CURRENCY = {
    Market.CN: "CNY",
    Market.HK: "HKD",
    Market.US: "USD",
    Market.GLOBAL: "USD",
}


# ---------------------------------------------------------------------------
# 号段判断（移植基线 tdx_quant.datafeed 的已验证口径）
# ---------------------------------------------------------------------------
def _is_bond_num(num: str) -> bool:
    """可转债号段：沪 110/111/113/118，深 123/127/128。"""
    return len(num) == 6 and num.startswith(("110", "111", "113", "118", "123", "127", "128"))


def _bond_prefix(num: str) -> str:
    return "sh" if num.startswith(("110", "111", "113", "118")) else "sz"


def _is_etf_num(num: str, pre: Optional[str]) -> bool:
    """场内 ETF/LOF：上交所 50/51/52/56/58 开头，深交所 15/16 开头。"""
    if pre == "sh":
        return num.startswith(("50", "51", "52", "56", "58"))
    if pre == "sz":
        return num.startswith(("15", "16"))
    return False


def _etf_prefix(num: str) -> str:
    return "sh" if num[0] == "5" else "sz"


def _is_index_nums(num: str, pre: Optional[str]) -> bool:
    """A 股指数号段：沪 000/880/930/950，深 399/980/899。

    无前缀时只认 399/930/950 这些**不存在个股**的号段；
    真正多义的 ``000001`` 不在此列（按个股解释）。
    """
    if pre == "sh":
        return num.startswith(("000", "880", "930", "950"))
    if pre == "sz":
        return num.startswith(("399", "980", "899"))
    if pre == "bj":
        return False
    return num.startswith(("399", "930", "950"))


def _index_prefix(num: str) -> str:
    return "sh" if num.startswith(("000", "880", "930", "950")) else "sz"


def _stock_prefix(num: str) -> str:
    """6 位个股补交易所前缀：6/5 → sh，4/8/92 → bj，其余 → sz。"""
    if num[0] in ("6", "5"):
        return "sh"
    if num[0] in ("4", "8") or num.startswith("92"):
        return "bj"
    return "sz"


def _a_kind(pre: str, num: str) -> InstrumentKind:
    if pre in ("sh", "sz") and _is_bond_num(num):
        return InstrumentKind.BOND
    if pre in ("sh", "sz") and _is_etf_num(num, pre):
        return InstrumentKind.ETF
    if _is_index_nums(num, pre):
        return InstrumentKind.INDEX
    return InstrumentKind.STOCK


def _cn_without_prefix(num: str) -> Tuple[Market, InstrumentKind, str]:
    """6 位数字无前缀：ETF/可转债按号段识别，其余一律按个股（多义代码不猜）。"""
    if _is_bond_num(num):
        return Market.CN, InstrumentKind.BOND, _bond_prefix(num) + num
    if _is_etf_num(num, "sh") or _is_etf_num(num, "sz"):
        return Market.CN, InstrumentKind.ETF, _etf_prefix(num) + num
    if _is_index_nums(num, None):
        return Market.CN, InstrumentKind.INDEX, _index_prefix(num) + num
    return Market.CN, InstrumentKind.STOCK, _stock_prefix(num) + num


# ---------------------------------------------------------------------------
# 公开 API
# ---------------------------------------------------------------------------
def detect_market(symbol: str) -> Tuple[Market, InstrumentKind, str]:
    """识别 ``symbol`` 的市场/品种，并返回供应方可直接使用的规范化代码。

    返回 ``(market, kind, code)``。无法识别时抛 :class:`DataError`，
    错误信息里给出可用的写法示例。
    """
    if not isinstance(symbol, str):
        raise DataError(f"代码必须是字符串，收到 {type(symbol).__name__}：{symbol!r}。{CODE_HELP}")
    s = symbol.strip().upper()
    if not s:
        raise DataError(f"代码不能为空。{CODE_HELP}")

    if s.startswith("^"):
        if not _RE_GLOBAL.fullmatch(s):
            raise DataError(f"全球指数代码写法不正确：{symbol!r}。{CODE_HELP}")
        return Market.GLOBAL, InstrumentKind.INDEX, s

    m = _RE_A_PREFIXED.fullmatch(s)
    if m:
        pre = m.group(1).lower()
        num = m.group(2)
        return Market.CN, _a_kind(pre, num), pre + num

    # 带交易所前缀但位数不对：明确报错，不能落到后面的美股兜底规则里被当成代码。
    if re.fullmatch(r"(SH|SZ|BJ)\d+", s):
        raise DataError(
            f"A 股代码应为 sh/sz/bj + 6 位数字：{symbol!r} 位数不对。{CODE_HELP}"
        )

    if _RE_SIX_DIGITS.fullmatch(s):
        return _cn_without_prefix(s)

    m = _RE_HK_SUFFIX.fullmatch(s)
    if m:
        return Market.HK, InstrumentKind.STOCK, m.group(1).zfill(5)

    if _RE_HK_FIVE.fullmatch(s):
        return Market.HK, InstrumentKind.STOCK, s

    if _RE_FUTURES.fullmatch(s):
        return Market.CN, InstrumentKind.FUTURES, s

    if _RE_US.fullmatch(s):
        return Market.US, InstrumentKind.STOCK, s

    raise DataError(f"无法识别代码 {symbol!r}。{CODE_HELP}")


def normalize(symbol: str, kind: InstrumentKind | None = None, name: str = "") -> Instrument:
    """把各种写法的代码规范化成 :class:`Instrument`（纯函数，无 IO）。

    ``kind`` 不为 ``None`` 时覆盖自动识别出的品种（用于用户显式声明），
    ``name`` 为空时契约层会把代码当作名称。
    """
    market, detected_kind, code = detect_market(symbol)
    if kind is None:
        final_kind = detected_kind
    elif isinstance(kind, InstrumentKind):
        final_kind = kind
    else:
        try:
            final_kind = InstrumentKind(str(kind))
        except ValueError as exc:  # noqa: PERF203 - 仅错误分支
            allowed = "、".join(k.value for k in InstrumentKind)
            raise DataError(f"非法品种 {kind!r}；可选值：{allowed}") from exc
    return Instrument(
        symbol=code,
        market=market,
        kind=final_kind,
        name=name or "",
        currency=_CURRENCY[market],
    )


# ---------------------------------------------------------------------------
# 数据层内部通用工具（日期与复权口径统一在这里，避免各模块各写一套）
# ---------------------------------------------------------------------------
def as_date_str(value=None, default: Optional[str] = None, field: str = "日期") -> str:
    """把 ``str`` / ``date`` / ``datetime`` / ``pd.Timestamp`` 统一为 ``YYYY-MM-DD``。

    空值（``None`` / ``""``）取 ``default``；仍为空或无法解析时抛 :class:`DataError`。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        if default is None:
            raise DataError(f"{field}不能为空")
        value = default
    try:
        ts = pd.Timestamp(value)
    except Exception as exc:  # noqa: BLE001 - 统一转数据层错误
        raise DataError(f"{field} 无法解析为日期：{value!r}（示例：2024-01-02 / 20240102）") from exc
    if pd.isna(ts):
        raise DataError(f"{field} 无法解析为日期：{value!r}（示例：2024-01-02）")
    return ts.strftime("%Y-%m-%d")


#: 复权口径别名：默认前复权；不复权写 ``none`` / 空字符串。
_ADJUST_ALIASES = {
    "qfq": "qfq",
    "前复权": "qfq",
    "hfq": "hfq",
    "后复权": "hfq",
    "none": "none",
    "raw": "none",
    "bfq": "none",
    "不复权": "none",
    "": "none",
}


def normalize_adjust(adjust: str) -> str:
    """复权口径归一化：``qfq`` / ``hfq`` / ``none``；未知口径抛 :class:`DataError`。"""
    key = str(adjust or "").strip().lower()
    if key in _ADJUST_ALIASES:
        return _ADJUST_ALIASES[key]
    raise DataError(f"不支持的复权方式 {adjust!r}；可选：qfq（前复权）/ hfq（后复权）/ none（不复权）")
