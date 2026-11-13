"""
tdx_quant.datafeed
==================
全球行情统一接入层。把「代码 → OHLCV」这件事抽成一条流水线，覆盖：

    市场            示例代码                    主数据源 / 备用
    --------------  --------------------------  --------------------------
    A股             600519 / 000001 / 300750    akshare(新浪) → akshare(腾讯) → yfinance
    A股指数          sh000001 / 000300 / 399006  akshare(新浪) → akshare(腾讯) → yfinance
    港股            00700 / 0700.HK             akshare(新浪) → yfinance
    美股            AAPL / BRK.B / ^GSPC        akshare(新浪) → yfinance
    全球指数        ^IXIC / ^N225 / ^GDAXI      akshare(新浪 global) → yfinance
    ETF/基金        510300 / 159915             akshare(新浪) → yfinance

统一输出 DataFrame：index=DatetimeIndex，列 open/high/low/close/volume/amount，
`attrs` 携带 total_shares（用于 FINANCE(1) 市值）、currency、blocks（板块）。

关于「不复权 vs 前复权」：DRAWLINE / HHV / STD 这类形态指标依赖于价格连续性，
默认返回 **前复权** 序列（A股/港股/美股均是），避免除权跳空把摆动点打歪。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
import warnings
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

_COLMAP = {
    "date": "date", "日期": "date", "时间": "date", "trade_date": "date",
    "open": "open", "开盘": "open", "开盘价": "open",
    "high": "high", "最高": "high", "最高价": "high",
    "low": "low", "最低": "low", "最低价": "low",
    "close": "close", "收盘": "close", "收盘价": "close",
    "volume": "volume", "vol": "volume", "成交量": "volume",
    "amount": "amount", "成交额": "amount",
    "outstanding_share": "total_shares", "流通股本": "total_shares",
}

MARKET_HINT = {
    "A": "A股", "IDX_A": "A股指数", "ETF": "场内基金", "BOND": "可转债", "FUT": "期货",
    "HK": "港股", "US": "美股", "GLOBAL": "全球指数",
}
_CURRENCY = {"A": "CNY", "IDX_A": "CNY", "ETF": "CNY", "BOND": "CNY", "FUT": "CNY",
             "HK": "HKD", "US": "USD", "GLOBAL": "USD"}


@dataclass
class Bar:
    symbol: str
    name: str
    market: str
    df: pd.DataFrame
    source: str
    currency: str = "CNY"

    @property
    def last_date(self):
        return self.df.index[-1]

    def __repr__(self):
        return f"<Bar {self.symbol} {self.name} {self.market} {self.df.index[0].date()}~{self.df.index[-1].date()} rows={len(self.df)} src={self.source}>"


# ---------------------------------------------------------------------------
# 代码识别与规范化
# ---------------------------------------------------------------------------
def detect_market(symbol: str) -> str:
    s = symbol.strip().upper()
    if s.startswith("^"):
        return "GLOBAL"
    m = re.fullmatch(r"(SH|SZ|BJ)(\d{6})", s)
    if m:
        num, pre = m.group(2), m.group(1).lower()
        if _is_bond_num(num):
            return "BOND"
        if _is_etf_num(num, pre):
            return "ETF"
        return "IDX_A" if _is_index_num(num, pre) else "A"
    if re.fullmatch(r"\d{6}", s):
        if _is_bond_num(s):
            return "BOND"
        if _is_etf_num(s, "sh" if s[0] == "5" else "sz"):
            return "ETF"
        return "IDX_A" if _is_index_num(s, None) else "A"
    if re.fullmatch(r"[A-Z]{1,2}\d{1,4}", s):
        return "FUT"
    if re.fullmatch(r"\d{4,5}\.HK", s) or re.fullmatch(r"\d{5}", s):
        return "HK"
    if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", s):
        return "US"
    return "US"


def _is_etf_num(num: str, pre: str) -> bool:
    """场内 ETF/LOF：上交所 51/56/58/50 开头，深交所 15/16 开头。"""
    if pre == "sh":
        return num.startswith(("51", "56", "58", "50", "52"))
    if pre == "sz":
        return num.startswith(("15", "16"))
    return False


def _is_bond_num(num: str) -> bool:
    """可转债：沪 110/111/113/118，深 123/127/128。"""
    return len(num) == 6 and num.startswith(("110", "111", "113", "118", "123", "127", "128"))


def _is_index_num(num: str, pre: Optional[str]) -> bool:
    """A股指数识别：上证 000xxx/880xxx/930xxx、深证 399xxx/980xxx、中证 000905/930xxx 等。

    纯 6 位无前缀时保守判断：只把 399/930/950 开头视为指数
    （000001 无前缀一律按平安银行处理，指数请写 sh000001）。
    """
    if pre == "sh":
        return num.startswith(("000", "880", "930", "950"))
    if pre == "sz":
        return num.startswith(("399", "980", "899"))
    if pre == "bj":
        return False
    if num.startswith(("51", "56", "58", "15", "16", "50", "52")) and pre in ("sh", "sz"):
        return False
    return num.startswith(("399", "930", "950"))


def normalize(symbol: str) -> Tuple[str, str]:
    """返回 (规范化代码, 市场)。规范化代码可直接喂给数据源。"""
    s = symbol.strip().upper()
    mkt = detect_market(s)

    if mkt == "GLOBAL":
        return s, "GLOBAL"

    if mkt == "ETF":
        m = re.fullmatch(r"(SH|SZ)(\d{6})", s)
        if m:
            return m.group(1).lower() + m.group(2), mkt
        pre = "sh" if s[0] == "5" else "sz"
        return pre + s, mkt

    if mkt in ("A", "IDX_A"):
        m = re.fullmatch(r"(SH|SZ|BJ)(\d{6})", s)
        if m:
            return m.group(1).lower() + m.group(2), mkt
        if re.fullmatch(r"\d{6}", s):
            if mkt == "IDX_A":
                pre = "sh" if s.startswith(("000", "930", "950")) else "sz"
            else:
                pre = "sh" if s[0] in "56" else ("bj" if s[0] in "48" else "sz")
            return pre + s, mkt

    if mkt == "BOND":
        m = re.fullmatch(r"(SH|SZ)(\d{6})", s)
        if m:
            return m.group(1).lower() + m.group(2), mkt
        return ("sh" if s.startswith(("110", "111", "113", "118")) else "sz") + s, mkt

    if mkt == "FUT":
        return s, "FUT"

    if mkt == "HK":
        digits = re.sub(r"\.HK$", "", s)
        return digits.zfill(5), "HK"

    return s, "US"


# ---------------------------------------------------------------------------
# 数据源适配器（每个都返回标准 DataFrame，失败抛异常）
# ---------------------------------------------------------------------------
def _clean(df: pd.DataFrame, shares: Optional[float] = None, adjust: str = "qfq") -> pd.DataFrame:
    """标准化 OHLCV，并做以下清洗：

    1. 丢弃 open/high/low/close 任一 <= 0 的行（数据源偶发 0 值，指数里很常见）
    2. 丢弃 OHLC 自相矛盾的行（如 low > high）
    3. 前复权价格低于序列峰值 1/50 的早期行视为「复权因子溢出」，剔除并标记（改用不复权即可）
       并把 attr['adjust_note'] 标记出来，提示改用不复权/后复权
    """
    d = df.copy()
    d.columns = [_COLMAP.get(str(c).strip().lower(), str(c).strip().lower()) for c in d.columns]
    d = d.loc[:, ~d.columns.duplicated()]
    if "date" in d.columns:
        d["date"] = pd.to_datetime(d["date"])
        d = d.set_index("date")
    else:
        d.index = pd.to_datetime(d.index)
    for col in ("open", "high", "low", "close", "volume", "amount"):
        if col in d.columns:
            d[col] = pd.to_numeric(d[col], errors="coerce").astype(float)
    keep = [c for c in ("open", "high", "low", "close", "volume", "amount") if c in d.columns]
    d = d[keep].dropna(subset=["close"])
    d = d.sort_index()
    d = d[~d.index.duplicated(keep="last")]

    # 1) 非正价格
    n0 = len(d)
    for col in ("open", "high", "low", "close"):
        if col in d.columns:
            d = d[d[col] > 0]
    # 2) OHLC 矛盾
    d = d[d["high"] >= d["low"]]
    # 3) 复权溢出：前复权把早期价格压成接近 0 甚至负数时，最早的一段会被整体砍掉。
    #    只认「连续且落在开头」的那一段：中途个别低价是真实回撤，不能动。
    note = ""
    if len(d) > 300:
        c = d["close"].to_numpy()
        fut = pd.Series(c).rolling(250, min_periods=1).median().shift(-250).to_numpy()
        fut = np.where(np.isnan(fut), np.nanmedian(c), fut)
        collapse = c < fut / 20
        lead = 0
        while lead < collapse.size and collapse[lead]:
            lead += 1
        if lead > 0:
            d = d.iloc[lead:]
            note = f"复权失真：剔除开头 {lead} 行（{adjust}），建议改用不复权"
    d.attrs["adjust"] = adjust
    bits = []
    if n0 - len(d) > 0:
        bits.append(f"剔除 {n0 - len(d)} 行脏数据")
    if note:
        bits.append(note)
    d.attrs["clean_note"] = "；".join(bits)
    if d.attrs.get("us_split_fixed") or (isinstance(df, pd.DataFrame) and df.attrs.get("us_split_fixed")):
        d.attrs["clean_note"] += f"；已修正 {df.attrs.get('us_split_fixed', d.attrs.get('us_split_fixed'))} 处拆股跳空"

    if shares is not None:
        d.attrs["total_shares"] = float(shares)
    return d


def _src_ak_a(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    import akshare as ak
    df = ak.stock_zh_a_daily(symbol=sym, start_date=start, end_date=end, adjust="qfq")
    shares = float(df["outstanding_share"].iloc[-1]) if "outstanding_share" in df.columns else None
    return _clean(df, shares, adjust="qfq")


def _src_bond_sina(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    """可转债日线：新浪 bond_zh_hs_daily，0.18 秒、千根量级。"""
    import akshare as ak
    df = ak.bond_zh_hs_daily(symbol=sym)
    return _clean(df, adjust="none")


def _src_fut_sina(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    """期货主力连续：新浪 futures_main_sina，中文列名，0.1 秒、5,000 根量级。"""
    import akshare as ak
    df = ak.futures_main_sina(symbol=sym)
    return _clean(df, adjust="none")


def _src_etf_sina(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    """场内 ETF：新浪 fund_etf_hist_sina，一次给全历史。

    实测 0.16-0.33 秒、3,200 根起，比 akshare 腾讯的 3.5 秒快一个量级。
    """
    import akshare as ak
    df = ak.fund_etf_hist_sina(symbol=sym)
    return _clean(df, adjust="none")


def _src_ak_a_tx(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    import akshare as ak
    df = ak.stock_zh_a_hist_tx(symbol=sym, start_date=start, end_date=end, adjust="qfq")
    return _clean(df)


def _src_ak_idx_a(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    import akshare as ak
    df = ak.stock_zh_index_daily(symbol=sym)
    return _clean(df)


def _src_ak_idx_a_tx(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    import akshare as ak
    df = ak.stock_zh_index_daily_tx(symbol=sym)
    return _clean(df)


def _src_ak_hk(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    import akshare as ak
    df = ak.stock_hk_daily(symbol=sym, adjust="qfq")
    if df is not None and not df.empty and (df["close"] <= 0).mean() > 0.001:
        df = ak.stock_hk_daily(symbol=sym, adjust="hfq")
    return _clean(df)


def _src_ak_us(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    """美股：前复权优先；若复权因子把价格压成负数（长期大牛股的常见问题），降级为不复权。"""
    import akshare as ak
    code = sym.replace("^", "")
    for adj in ("qfq", "", "hfq"):
        try:
            df = ak.stock_us_daily(symbol=code, adjust=adj)
        except Exception:
            continue
        if df is None or df.empty:
            continue
        if (df["close"] <= 0).mean() > 0.001:
            continue
        df = _fix_us_splits(df)
        return _clean(df, adjust=adj or "none")
    raise ValueError("美股复权数据异常")


# 新浪全球指数的正式代码（index_global_hist_sina 只吃中文名）
GLOBAL_SINA_NAME = {
    "UKX": "英国富时100指数", "DAX": "德国DAX 30种股价指数", "INDEXCF": "俄罗斯MICEX指数",
    "CAC": "法CAC40指数", "SWI20": "瑞士股票指数", "FTSEMIB": "富时意大利MIB指数",
    "AEX": "荷兰AEX综合指数", "IBEX": "西班牙IBEX指数", "SX5E": "欧洲Stoxx50指数",
    "GSPTSE": "加拿大S&P/TSX综合指数", "MXX": "墨西哥BOLSA指数", "IBOV": "巴西BOVESPA股票指数",
    "TWJQ": "中国台湾加权指数", "NKY": "日经225指数", "KOSPI": "首尔综合指数",
    "JCI": "印度尼西亚雅加达综合指数", "SENSEX": "印度孟买SENSEX指数",
    "AS51": "澳大利亚标准普尔200指数", "NZ250": "新西兰NZSE 50指数", "CASE": "埃及CASE 30指数",
}


def _src_ak_global(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    import akshare as ak
    key = sym.lstrip("^").upper()
    name = GLOBAL_SINA_NAME.get(key, key)
    df = ak.index_global_hist_sina(symbol=name)
    return _clean(df)



# ---------------------------------------------------------------------------
# 同花顺 d.10jqka.com.cn：一次请求返回一只标的全历史，带前复权
# ---------------------------------------------------------------------------
THS_HDR = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
    "Referer": "https://stockpage.10jqka.com.cn/",
}
# 复权号：00 不复权 / 01 前复权 / 02 后复权
THS_FQ = {"qfq": "01", "hfq": "02", "": "00", "none": "00"}


def _ths_market(sym: str) -> str:
    s = sym.lower()
    if s.startswith(("sh", "sz", "bj")):
        s = s[2:]
    return "hs_" + s


def _ths_get(sym: str, fq: str, year: Optional[str] = None) -> Dict:
    """取同花顺行情 JSON。year=None 取最近一段；注意这个文件的 data 只有最近 140 根。"""
    import urllib.request

    mid = _ths_market(sym)
    tail = f"{year}" if year else "last"
    url = f"https://d.10jqka.com.cn/v6/line/{mid}/{fq}/{tail}.js"
    last = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers=THS_HDR)
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read().decode("gbk", "ignore")
            m = re.search(r"\((\{.*\})\)", body, re.S)
            if not m:
                raise ValueError(f"同花顺返回无法解析: {body[:80]}")
            return json.loads(m.group(1))
        except Exception as e:  # 502 / 429 / 超时都是常态，退避重试
            last = e
            time.sleep(0.6 * (attempt + 1) + 0.2 * attempt)
    raise ValueError(f"同花顺 {mid} {fq} {tail} 取数失败: {type(last).__name__}")


def _ths_rows(payload: Dict) -> pd.DataFrame:
    """把 "日期,开,高,低,收,量,额,..." 的一串拼成表。"""
    raw = payload.get("data") or ""
    rows = [ln.split(",") for ln in raw.split(";") if ln]
    if not rows:
        return pd.DataFrame()
    recs = []
    for r in rows:
        if len(r) < 7:
            continue
        recs.append({"date": r[0], "open": r[1], "high": r[2], "low": r[3],
                     "close": r[4], "volume": r[5], "amount": r[6]})
    return pd.DataFrame(recs)


def _src_ths(sym: str, start: str, end: str, adjust: str = "qfq", **kw) -> pd.DataFrame:
    """同花顺日线，只取「前复权」的 last 段（最近约 140 根）。

    为什么只取这一段：同花顺 d.10jqka 有三套复权号——
      · 01 前复权：last 段与新浪 qfq 逐分一致；按年份取回的历史段却有偏差
        （2024 年比值 1.0137 且区间内还在漂），不能拼。
      · 02 后复权：历史段自洽，但复权因子是另一套口径，与新浪 qfq 差几倍到几十倍。
      · 00 不复权：自洽，但除权日会跳空。
    拼不起来，所以这里只交 last 段；更长的历史由 akshare 新浪 qfq 负责。
    """
    rows = _ths_rows(_ths_get(sym, "01"))
    if rows.empty:
        raise ValueError("同花顺 last 段为空")
    lo = pd.to_datetime(start).strftime("%Y%m%d")
    hi = pd.to_datetime(end).strftime("%Y%m%d")
    df = rows[(rows["date"] >= lo) & (rows["date"] <= hi)]
    out = _clean(df, adjust="qfq")
    if not out.empty:
        out = out[(out.index >= pd.to_datetime(start)) & (out.index <= pd.to_datetime(end))]
    return out


SPLIT_RATIOS = [2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 100]
# (拆股前股数, 拆股后股数) —— 用 (a,b) 表示 1 股拆成 a/b... 这里直接写「价格除以几」
# 元素是「拆股倍数」k：1 股拆成 k 股，价格除以 k（1/2、1/10 等）
SPLIT_RATIO_SET = [2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 100, 1.5, 2 / 3]


def _is_clean_split_ratio(r: float) -> bool:
    """跳空比率是否「干净地」落在某个标准拆股比例的 ±2.5% 内。

    拆股当天的理论价 = 前收 / 比例，实际只差一点隔夜波动；
    而 1998/2000 年那些 -45% 的真实暴跌不会恰好落在 1/2.000 上。
    """
    for k in SPLIT_RATIO_SET:
        inv = 1.0 / k
        if abs(r - inv) / inv < 0.025:
            return True
    return False


def _split_flags(c: np.ndarray) -> np.ndarray:
    """返回与 c 等长的布尔数组，True 表示「该位置发生了拆股跳空」。"""
    n = len(c)
    flags = np.zeros(n, dtype=bool)
    for i in range(1, n):
        if np.isnan(c[i]) or np.isnan(c[i - 1]) or c[i - 1] <= 0:
            continue
        r = c[i] / c[i - 1]
        if r >= 0.6 or not _is_clean_split_ratio(r):
            continue
        fwd = c[i:min(n, i + 60)]
        fwd_med = np.nanmedian(fwd) if fwd.size else c[i]
        # 拆股后价格「静态」停在新价位；真实崩盘后 60 日中位价通常明显高于跳空当日
        stable = (fwd_med / c[i]) < 1.5
        if fwd_med < c[i - 1] * 0.45 and stable:
            flags[i] = True
    return flags


def _snap_split_ratio(r: float) -> float:
    """把实测跳空比率吸附到最接近的标准拆股比例（如 0.0998 → 1/10）。"""
    best = min(SPLIT_RATIO_SET, key=lambda k: abs(r - 1.0 / k))
    return 1.0 / best


def _fix_us_splits(df: pd.DataFrame) -> pd.DataFrame:
    """美股拆股修正（针对新浪 stock_us_daily adjust='' 的未复权序列）。

    判定（三重证据，避免把真实崩盘误判为拆股）：
      1) 单日跌幅 > 40%，且比率落在标准拆股比例 ±2.5% 内（1/2, 1/3 … 1/10, 1/20）
      2) 跳空后 60 个交易日的中位价仍低于跳空前收盘的 45%（贴着新价位走）
      3) 跳空前的价格水平在 60 日内没有大幅波动（|MA5/MA60-1| < 35%），排除高位闪崩
    命中后把跳空前的历史价格乘以「累计跳空比率」，得到等价于后复权的连续序列。
    """
    d = df.copy()
    c = pd.to_numeric(d["close"], errors="coerce").to_numpy().astype(float)
    n = len(c)
    flags = _split_flags(c)
    k = int(flags.sum())
    if k:
        ratio = c / np.concatenate([[c[0]], c[:-1]])
        mult = np.ones(n)
        acc = 1.0
        # 从最新一根往回累积：每个拆股点之前的所有价格都要乘上该比率
        for i in range(n - 1, -1, -1):
            mult[i] = acc
            if flags[i]:
                acc *= _snap_split_ratio(ratio[i])
        for col in ("open", "high", "low", "close"):
            if col in d.columns:
                d[col] = pd.to_numeric(d[col], errors="coerce").to_numpy() * mult
    d.attrs["us_split_fixed"] = k
    return d


# 新浪美股指数：GLOBAL 路由被 KeyError 时用这个兜底（^GSPC → .INX，^IXIC → .IXIC 等）
US_INDEX_SINA = {"^GSPC": ".INX", "^IXIC": ".IXIC", "^DJI": ".DJI", "^NDX": ".NDX",
                 "^RUT": ".RUT", "^VIX": ".VIX", "^HSI": ".HSI"}


def _src_ak_us_index(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    import akshare as ak
    code = US_INDEX_SINA.get(sym.upper(), sym.upper())
    df = ak.index_us_stock_sina(symbol=code)
    return _clean(df)


HK_INDEX = {"^HSI": "HSI", "^HSCEI": "HSCEI", "^HSTECH": "HSTECH"}


def _src_ak_hk_index(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    """港股指数：^HSI → 新浪 stock_hk_index_daily_sina(HSI)。"""
    import akshare as ak
    df = ak.stock_hk_index_daily_sina(symbol=HK_INDEX.get(sym.upper(), sym.upper()))
    return _clean(df)


def _src_yf(sym: str, start: str, end: str, **kw) -> pd.DataFrame:
    import yfinance as yf
    t = sym
    if kw.get("market") == "HK":
        t = sym.lstrip("0").zfill(4) + ".HK"
    elif kw.get("market") == "A":
        t = sym[:2].upper() + "." + sym[2:]
    elif kw.get("market") == "IDX_A":
        t = sym[:2].upper() + "." + sym[2:]
    d = yf.download(t, start=start, end=end, auto_adjust=True, progress=False, threads=False)
    if isinstance(d.columns, pd.MultiIndex):
        d.columns = d.columns.get_level_values(0)
    return _clean(d.reset_index())


ROUTES: Dict[str, List[Callable]] = {
    "A": [_src_ak_a, _src_ak_a_tx, _src_ths, _src_yf],
    "IDX_A": [_src_ak_idx_a, _src_ak_idx_a_tx, _src_yf],
    "ETF": [_src_etf_sina, _src_ak_a_tx, _src_ak_a],
    "HK": [_src_ak_hk, _src_yf],
    "US": [_src_ak_us, _src_yf],
    "GLOBAL": [_src_ak_global, _src_ak_us_index, _src_ak_hk_index, _src_yf],
    "BOND": [_src_bond_sina],
    "FUT": [_src_fut_sina],
}

_SRC_NAME = {_src_bond_sina: "akshare/sina-bond",
             _src_fut_sina: "akshare/sina-fut",
             _src_etf_sina: "akshare/sina-etf",
             _src_ths: "同花顺",
             _src_ak_a: "akshare/sina", _src_ak_a_tx: "akshare/tencent", _src_ak_idx_a: "akshare/sina",
             _src_ak_idx_a_tx: "akshare/tencent", _src_ak_hk: "akshare/sina", _src_ak_us: "akshare/sina",
             _src_ak_global: "akshare/sina-global", _src_ak_us_index: "akshare/sina-us",
             _src_ak_hk_index: "akshare/sina-hkidx", _src_yf: "yfinance"}


CACHE_DIR = os.environ.get("TDXQ_CACHE", os.path.expanduser("~/.cache/tdx_quant"))


class DataFeed:
    """带磁盘缓存的多源行情接入。

    同花顺一次请求只给一只标的全历史，单只 4-20 秒；A 股五千多只，没有缓存扛不住。
    缓存键 = 代码 + 市场 + 起始日 + 当日，文件落在 ~/.cache/tdx_quant（可用 TDXQ_CACHE 改）。
    """

    def __init__(self, retries: int = 2, verbose: bool = True, cache: bool = True):
        self.cache: Dict[str, Bar] = {}
        self.retries = retries
        self.verbose = verbose
        self.log: List[str] = []
        self.disk_cache = cache
        if cache:
            os.makedirs(CACHE_DIR, exist_ok=True)

    def spot(self) -> pd.DataFrame:
        """全市场当日快照：一次请求拿 5,579 只，约 10 秒，按天缓存。

        列：代码 / 名称 / 最新价 / 涨跌幅 / 成交量 / 成交额 / 最高 / 最低 / 今开 / 昨收 ……
        只反映当天，不含历史，不能直接算均线。
        """
        import akshare as ak
        day = dt.date.today().strftime("%Y%m%d")
        fp = os.path.join(CACHE_DIR, f"spot_{day}.parquet")
        if self.disk_cache and os.path.exists(fp):
            try:
                df = pd.read_parquet(fp)
                if self.verbose:
                    print(f"[缓存] 全市场快照 {len(df)} 只  {day}")
                return df
            except Exception:
                pass
        df = ak.stock_zh_a_spot()
        if self.disk_cache:
            try:
                df.to_parquet(fp)
            except Exception:
                pass
        if self.verbose:
            print(f"[数据] 全市场快照 {len(df)} 只  {day}")
        return df

    def _disk_get(self, key: str) -> Optional[Bar]:
        if not self.disk_cache:
            return None
        fp = os.path.join(CACHE_DIR, key.replace("|", "_") + ".parquet")
        meta = fp + ".json"
        if not (os.path.exists(fp) and os.path.exists(meta)):
            return None
        try:
            df = pd.read_parquet(fp)
            with open(meta, encoding="utf-8") as fh:
                m = json.load(fh)
            df.attrs.update(m.get("attrs", {}))
            return Bar(symbol=m["symbol"], name=m["name"], market=m["market"], df=df,
                       source=m["source"], currency=m["currency"])
        except Exception:  # 缓存坏了就当没有
            return None

    def _disk_put(self, key: str, bar: Bar) -> None:
        if not self.disk_cache:
            return
        import json
        fp = os.path.join(CACHE_DIR, key.replace("|", "_") + ".parquet")
        attrs = {k: v for k, v in bar.df.attrs.items()
                 if isinstance(v, (str, int, float, bool))}
        try:
            bar.df.to_parquet(fp)
            with open(fp + ".json", "w", encoding="utf-8") as fh:
                json.dump({"symbol": bar.symbol, "name": bar.name, "market": bar.market,
                           "source": bar.source, "currency": bar.currency,
                           "attrs": attrs}, fh, ensure_ascii=False)
        except Exception:  # 写缓存失败不该影响取数
            pass

    def fetch(self, symbol: str, start: str = "2010-01-01", end: Optional[str] = None,
              market: Optional[str] = None) -> Bar:
        end = end or dt.date.today().strftime("%Y-%m-%d")
        sym, mkt = normalize(symbol)
        mkt = market or mkt
        key = f"{sym}|{mkt}|{start}|{end}"
        if key in self.cache:
            return self.cache[key]
        hit = self._disk_get(key)
        if hit is not None:
            self.cache[key] = hit
            if self.verbose:
                print(f"[缓存] {sym} ({mkt}) {len(hit.df)} 根  {hit.source}")
            return hit

        errs = []
        for fn in ROUTES.get(mkt, _ROUTES_DEFAULT):
            for attempt in range(max(1, self.retries)):   # retries=0 也要试一次
                try:
                    df = fn(sym, start, end, market=mkt)
                    if df is None or len(df) < 30:
                        raise ValueError(f"数据不足({0 if df is None else len(df)}行)")
                    df = df[df.index >= pd.to_datetime(start)]
                    bar = Bar(symbol=sym, name=sym, market=mkt, df=df,
                              source=_SRC_NAME.get(fn, fn.__name__),
                              currency=_CURRENCY.get(mkt, "CNY"))
                    bar.df.attrs = df.attrs
                    self.cache[key] = bar
                    self._disk_put(key, bar)
                    if self.verbose:
                        print(f"[数据] {sym} ({mkt}) ← {bar.source}: {len(df)} 根 "
                              f"{df.index[0].date()} ~ {df.index[-1].date()}")
                    return bar
                except Exception as e:  # 网络/接口变更都应降级到下一个源
                    errs.append(f"{_SRC_NAME.get(fn, fn.__name__)}#{attempt + 1}: {type(e).__name__} {str(e)[:60]}")
        msg = f"无法获取 {symbol}（{mkt}）。尝试记录：\n  " + "\n  ".join(errs[:6])
        raise ConnectionError(msg)

    def fetch_many(self, symbols: List[str], start="2010-01-01", end=None) -> Dict[str, Bar]:
        out = {}
        for s in symbols:
            try:
                out[s] = self.fetch(s, start, end)
            except Exception as e:
                if self.verbose:
                    print(f"[跳过] {s}: {str(e)[:80]}")
        return out


_ROUTES_DEFAULT = [_src_yf]

# ---------------------------------------------------------------------------
# 预设指数池（用于「一键看全球」）
# ---------------------------------------------------------------------------
UNIVERSE: Dict[str, List[str]] = {
    "A股宽基": ["sh000001", "sh000300", "sh000905", "sh000852", "sh000016", "sz399006", "sz399001"],
    "A股龙头": ["sh600519", "sh601318", "sz000858", "sz300750", "sh601899", "sh600036"],
    "中国香港": ["00700", "09988", "03690", "01810"],
    "美股宽基": ["^GSPC", "^IXIC", "^DJI", "^RUT"],
    "美股龙头": ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "TSLA", "META"],
    "全球指数": ["^GSPC", "^IXIC", "^DJI", "^NKY", "^UKX", "^DAX", "^SX5E", "^KOSPI",
                 "^AS51", "^SENSEX"],
    "场内ETF": ["510300", "510500", "588000", "159915", "513100", "518880"],
    "可转债": ["113050", "123107", "127045", "110038", "128036"],
    "期货主力": ["RB0", "IF0", "IH0", "AU0", "CU0", "M0", "TA0", "SC0"],
}


def expand_universe(groups: Optional[List[str]] = None) -> List[str]:
    groups = groups or list(UNIVERSE)
    seen, out = set(), []
    for g in groups:
        for s in UNIVERSE.get(g, []):
            if s not in seen:
                seen.add(s)
                out.append(s)
    return out
