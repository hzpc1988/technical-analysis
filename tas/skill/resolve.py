"""标的解析：代码 / 中文名 / 拼音简称 → ``Instrument``。

三层解析，逐层降级、**绝不猜**：

1. **代码**：走数据层 ``normalize``（纯本地、离线可用）；
2. **内置别名**：常用指数与龙头股的别名表（离线可用，见 :data:`ALIASES`）；
3. **联网查询**：腾讯 suggest 接口（smartbox）按名称/拼音检索；命中多个时按
   “精确同名 → A股 → ETF → 指数 → 港美股” 排序，仍并列则**列候选报错**，
   由用户/调用方选择，不替他拍板。

降级纪律：

- 网络不可用 → 只用前两层；报错里给“可复制的代码写法”，不要求用户去查；
- 查询返回 0 条 → ``DataError``（中文，给写法示例）；
- 返回多个无法分优先级的候选 → :class:`AmbiguousInstrument`（带候选清单）；
- 同名的沪深两市指数代码（如 sh000300 / sz399300）默认取沪市，**写进错误信息与文档**，
  需要深市时显式输入代码。
"""
from __future__ import annotations

import codecs
import json
import math
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..contracts import (
    DataError,
    Instrument,
    InstrumentKind,
    Market,
    TASError,
)

#: 内置别名（离线可用）：别名 → (数据层 normalize 认识的代码, 展示名)。
#: 顺序：先查别名再走代码解析——否则 `hs300`/`cyb` 这类拼音简称会被当成美股代码。
ALIASES: Dict[str, Tuple[str, str]] = {
    # 指数
    "上证": ("sh000001", "上证指数"),
    "上证指数": ("sh000001", "上证指数"),
    "上证综指": ("sh000001", "上证指数"),
    "沪深300": ("sh000300", "沪深300"),
    "沪深三百": ("sh000300", "沪深300"),
    "hs300": ("sh000300", "沪深300"),
    "上证50": ("sh000016", "上证50"),
    "中证500": ("sh000905", "中证500"),
    "zz500": ("sh000905", "中证500"),
    "中证1000": ("sh000852", "中证1000"),
    "创业板": ("sz399006", "创业板指"),
    "创业板指": ("sz399006", "创业板指"),
    "cyb": ("sz399006", "创业板指"),
    "深证成指": ("sz399001", "深证成指"),
    "科创50": ("sh000688", "科创50"),
    # 常见个股（别名/简称）
    "茅台": ("sh600519", "贵州茅台"),
    "贵州茅台": ("sh600519", "贵州茅台"),
    "五粮液": ("sz000858", "五粮液"),
    "平安银行": ("sz000001", "平安银行"),
    "招商银行": ("sh600036", "招商银行"),
    "中国平安": ("sh601318", "中国平安"),
    "宁德时代": ("sz300750", "宁德时代"),
    "比亚迪": ("sz002594", "比亚迪"),
    "美的集团": ("sz000333", "美的集团"),
    "格力电器": ("sz000651", "格力电器"),
    "中国石油": ("sh601857", "中国石油"),
    "中国神华": ("sh601088", "中国神华"),
    "长江电力": ("sh600900", "长江电力"),
    "东方财富": ("sz300059", "东方财富"),
    "海康威视": ("sz002415", "海康威视"),
    "伊利股份": ("sh600887", "伊利股份"),
    "恒瑞医药": ("sh600276", "恒瑞医药"),
    "中信证券": ("sh600030", "中信证券"),
    "紫金矿业": ("sh601899", "紫金矿业"),
    "万华化学": ("sh600309", "万华化学"),
    "隆基绿能": ("sh601012", "隆基绿能"),
    "汇川技术": ("sz300124", "汇川技术"),
    "海螺水泥": ("sh600585", "海螺水泥"),
    "国电南瑞": ("sh600406", "国电南瑞"),
    "中国联通": ("sh600050", "中国联通"),
    "工商银行": ("sh601398", "工商银行"),
    "建设银行": ("sh601939", "建设银行"),
    "农业银行": ("sh601288", "农业银行"),
    "中国银行": ("sh601988", "中国银行"),
    "中国中免": ("sh601888", "中国中免"),
    "药明康德": ("sh603259", "药明康德"),
    "立讯精密": ("sz002475", "立讯精密"),
    "京东方A": ("sz000725", "京东方A"),
    "三一重工": ("sh600031", "三一重工"),
    "上汽集团": ("sh600104", "上汽集团"),
    "万科A": ("sz000002", "万科A"),
    # 常见 ETF（值用数据层 normalize 的规范写法：带交易所前缀）
    "沪深300ETF": ("sh510300", "沪深300ETF"),
    "中证500ETF": ("sh510500", "中证500ETF"),
    "创业板ETF": ("sz159915", "创业板ETF"),
    "科创50ETF": ("sh588000", "科创50ETF"),
    "黄金ETF": ("sh518880", "黄金ETF"),
    "纳斯达克ETF": ("sh513100", "纳斯达克ETF"),
}

#: 常见“非标的”词，避免把用户的口头语当成标的去解析
STOPWORDS = frozenset(
    {
        "帮助", "help", "用法", "怎么用", "分析", "看一下", "看下", "跑一下", "跑",
        "选股", "筛选", "选股器", "筛一下", "扫描", "批量读数", "谢谢", "你好", "继续",
    }
)

_MARKETS = {"sh": (Market.CN, "sh"), "sz": (Market.CN, "sz"), "bj": (Market.CN, "bj"),
            "hk": (Market.HK, "hk"), "us": (Market.US, "us")}

_TYPE_TO_KIND = {
    "GP-A": InstrumentKind.STOCK,
    "GP": InstrumentKind.STOCK,
    "ZS": InstrumentKind.INDEX,
    "ETF": InstrumentKind.ETF,
    "LOF": InstrumentKind.FUND,
    "FJ": InstrumentKind.FUND,
}

#: 联网查询结果排序：精确同名优先，再按品种，再按市场（A 股优先）
_KIND_PRIORITY = {
    InstrumentKind.STOCK: 0,
    InstrumentKind.ETF: 1,
    InstrumentKind.INDEX: 2,
    InstrumentKind.FUND: 3,
    InstrumentKind.BOND: 4,
    InstrumentKind.OTHER: 9,
}


class InstrumentResolveError(TASError):
    """标的解析失败（带可复制写法的中文说明）。"""


class AmbiguousInstrument(InstrumentResolveError):
    """名称命中多个标的且无法按文档规则定唯一者：列候选，不猜。"""

    def __init__(self, query: str, candidates: Sequence[Instrument]):
        self.query = query
        self.candidates = list(candidates)
        lines = "\n".join(
            f"  {idx + 1}) {inst.display:<24} {inst.symbol:<12} {inst.kind.text}"
            for idx, inst in enumerate(self.candidates)
        )
        super().__init__(f"{query!r} 命中 {len(self.candidates)} 个标的，请改用代码指定：\n{lines}")


# ---------------------------------------------------------------------------
# 联网查询（可注入，测试不联网）
# ---------------------------------------------------------------------------
SUGGEST_URL = "https://smartbox.gtimg.cn/s3/?q={query}&t=all"
_QUERY_CACHE: Dict[str, str] = {}


def _http_get(url: str, timeout: float = 8.0) -> str:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TAS/1.0",
            "Referer": "https://finance.qq.com",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def tencent_suggest(query: str) -> str:
    """真实查询函数（带进程内缓存）。测试用注入的假函数替代。"""
    key = f"q={query}"
    if key in _QUERY_CACHE:
        return _QUERY_CACHE[key]
    text = _http_get(SUGGEST_URL.format(query=urllib.parse.quote(query)))
    _QUERY_CACHE[key] = text
    return text


_UHINT = re.compile(r'v_hint="([^"]*)"')


def parse_suggest(text: str) -> List[Tuple[str, str, str, str, str]]:
    """解析 smartbox 返回：``market~code~name~pinyin~type``，条间 ``^``。

    返回 [(market, code, name, pinyin, type)]；空/坏响应返回 []。
    """
    match = _UHINT.search(text or "")
    if not match:
        return []
    payload = match.group(1)
    if not payload:
        return []
    try:
        payload = codecs.decode(payload, "unicode_escape")
    except Exception:  # noqa: BLE001 - 个别坏字符不阻断其它候选
        payload = payload.encode("latin-1", "backslashreplace").decode("unicode_escape", "replace")
    out: List[Tuple[str, str, str, str, str]] = []
    for entry in payload.split("^"):
        fields = entry.split("~")
        if len(fields) < 5:
            continue
        market, code, name, pinyin, kind = fields[0], fields[1], fields[2], fields[3], fields[4]
        if not code or not name:
            continue
        out.append((market, code, name, pinyin, kind))
    return out


def _to_instrument(market_prefix: str, code: str, name: str, type_text: str) -> Optional[Instrument]:
    market, prefix = _MARKETS.get(market_prefix, (None, None))
    if market is None:
        return None
    kind = _TYPE_TO_KIND.get(type_text.split("-")[0] if type_text.startswith("GP") else type_text, InstrumentKind.OTHER)
    if type_text == "GP-A":
        kind = InstrumentKind.STOCK
    if market is Market.HK:
        symbol = code  # 港股代码保持 5 位
        return Instrument(symbol, Market.HK, kind, name, "HKD")
    if market is Market.US:
        return Instrument(code.upper(), Market.US, kind, name, "USD")
    symbol = f"{prefix}{code}"
    return Instrument(symbol, market, kind, name, "CNY")


def _choose(query: str, candidates: List[Tuple[Instrument, str]]) -> Instrument:
    """从查询结果里按文档规则挑唯一；挑不出就抛 AmbiguousInstrument。"""
    if not candidates:
        raise DataError(f"未找到与 {query!r} 匹配的标的；请改用代码，如 600519 / sh000300 / 510300。")
    if len(candidates) == 1:
        return candidates[0][0]

    exact = [(inst, name) for inst, name in candidates if name == query]
    pool = exact or candidates
    # 品种优先（A股 > ETF > 指数 > 港美股）
    pool.sort(key=lambda item: (_KIND_PRIORITY.get(item[0].kind, 9), 0 if item[0].market is Market.CN else 1))
    best_priority = _KIND_PRIORITY.get(pool[0][0].kind, 9)
    best = [item for item in pool if _KIND_PRIORITY.get(item[0].kind, 9) == best_priority]
    if len(best) == 1:
        return best[0][0]

    # 同品种同名：A 股优先；仍是同名指数则按文档约定取沪市
    cn = [item for item in best if item[0].market is Market.CN]
    if len(cn) == 1:
        return cn[0][0]
    if len(cn) > 1 and all(item[0].kind is InstrumentKind.INDEX for item in cn):
        sh = [item for item in cn if item[0].symbol.startswith("sh")]
        if len(sh) == 1:
            return sh[0][0]
    # 去重（同 key 只留一个），仍多个 → 列候选
    unique: Dict[str, Tuple[Instrument, str]] = {}
    for inst, name in best:
        unique.setdefault(inst.key, (inst, name))
    instruments = [inst for inst, _ in unique.values()]
    if len(instruments) == 1:
        return instruments[0]
    raise AmbiguousInstrument(query, instruments)


# ---------------------------------------------------------------------------
# 对外：解析与判定
# ---------------------------------------------------------------------------
def resolve_local(token: str) -> Optional[Instrument]:
    """只用本地信息（内置别名 + 代码）解析；失败返回 None、不抛错。

    顺序很重要：**先查别名表再走代码解析**。否则 `hs300`/`cyb` 这类拼音简称
    会被代码解析器当成美股代码（字母串），解析出一个错误但“看起来成功”的标的。
    """
    text = str(token).strip()
    if not text or text.lower() in STOPWORDS:
        return None
    lowered = text.lower()
    alias = ALIASES.get(text) or ALIASES.get(lowered) or ALIASES.get(text.upper())
    if alias:
        from ..data.normalize import normalize

        code, display_name = alias
        inst = normalize(code)
        return Instrument(inst.symbol, inst.market, inst.kind, display_name, inst.currency)
    # 纯小写字母（如 gti / aapl）：数据层会把它当美股代码大写接受，
    # 但 3 字母小写更可能是打错的命令（git → gti）。这类一律不本地解析，
    # 交给联网查询（aapl 可查到美股），查不到则明确报错——绝不猜。
    if re.fullmatch(r"[a-z]{1,5}", text):
        return None
    try:
        from ..data.normalize import normalize

        return normalize(text)
    except Exception:  # noqa: BLE001 - 本地解析失败，交给联网查询
        return None


def looks_like_instrument(token: str) -> bool:
    """触发词路由用：不联网判断“像不像一个标的”。

    认可：本地可解析的代码/别名、纯中文词（≤12 字，可能是股票名）、
    字母数字组合（可能是代码/拼音简称）。明确的口头语（帮助/分析…）返回 False。
    """
    text = str(token).strip().strip("，。！？、,.!?;；:：\"'“”‘’()（）[]【】 ")
    if not text or text.lower() in STOPWORDS:
        return False
    if resolve_local(text) is not None:
        return True
    if re.fullmatch(r"[\u4e00-\u9fa5]{2,6}", text):
        return True
    # 字母代码：只认「全大写」（AAPL/BRK.B）或 ^ 开头的全球指数；
    # 小写 3 字母（gti 这类打错的命令）不能进分析链路——绝不猜、绝不抢真命令。
    if re.fullmatch(r"\^[A-Za-z0-9.^]+", text):
        return True
    if re.fullmatch(r"[A-Z][A-Z0-9.]{1,11}", text):
        return True
    # 小写 4–5 字母：可能是美股简称（aapl/msft）；3 字母（gti）不认，避免抢打错的命令
    if re.fullmatch(r"[a-z]{4,5}", text):
        return True
    return False


def resolve_instrument(
    token: str,
    *,
    query: Optional[Callable[[str], str]] = None,
    use_network: bool = True,
) -> Instrument:
    """完整解析：本地 → 别名 → 联网查询（可关闭/可注入）。"""
    local = resolve_local(token)
    if local is not None:
        return local
    text = str(token).strip()
    if not text:
        raise DataError("标的为空；请给代码/名称，如 600519、sh000300。")
    if not use_network:
        raise DataError(
            f"无法在本地识别标的 {text!r}（离线模式不联网解析名称）。"
            "请改用代码：600519 / sh600519 / sh000300 / 510300 / 00700 / AAPL。"
        )
    query_fn = query or tencent_suggest
    try:
        raw = query_fn(text)
    except Exception as exc:  # noqa: BLE001 - 网络问题要给可操作信息
        raise InstrumentResolveError(
            f"联网解析 {text!r} 失败（{type(exc).__name__}）。网络不可用时请直接用代码，"
            "如 600519 / sh000300；常用名称也可先查 AGENTS.md 的别名表。"
        ) from exc
    parsed = parse_suggest(raw)
    candidates: List[Tuple[Instrument, str]] = []
    seen: set = set()
    for market_prefix, code, name, _pinyin, type_text in parsed:
        inst = _to_instrument(market_prefix, code, name, type_text)
        if inst is None or inst.key in seen:
            continue
        seen.add(inst.key)
        candidates.append((inst, name))
    instrument = _choose(text, candidates)
    # 名称查询得到的标的补上中文名（代码查询时保持 normalize 行为）
    if instrument.name == instrument.symbol and candidates:
        for inst, name in candidates:
            if inst.key == instrument.key:
                return Instrument(instrument.symbol, instrument.market, instrument.kind, name, instrument.currency)
    return instrument


__all__ = [
    "ALIASES",
    "STOPWORDS",
    "InstrumentResolveError",
    "AmbiguousInstrument",
    "resolve_local",
    "looks_like_instrument",
    "resolve_instrument",
    "parse_suggest",
    "tencent_suggest",
]
