"""多周期实测：5 秒 / 4 分 / 15 分 / 1 时 / 4 时 / 4 天 / 16 天。

基础数据只取最小可得的那一档，往上按「每 n 根一根」合成，与通达信一致：
    5 秒  ← 当日分笔（腾讯），只有一天
    4 分  ← 1 分钟 × 4
    15 分 ← 1 分钟 × 15
    1 时  ← 1 分钟 × 60
    4 时  ← 60 分钟 × 4（A 股一天正好 4 小时）
    4 天  ← 日线 × 4
    16 天 ← 日线 × 16

用法：python audit/multi_period.py 600519
"""
from __future__ import annotations

import sys
import time
import warnings

warnings.filterwarnings("ignore")

import akshare as ak
import numpy as np
import pandas as pd

from tdx_quant import fenxingbiduanshi as bs
from tdx_quant.resample import to_bars


def _bars(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d.columns = [str(c).lower() for c in d.columns]
    if "day" in d:
        d = d.rename(columns={"day": "date"})
    d["date"] = pd.to_datetime(d["date"])
    d = d.set_index("date").sort_index()
    for c in ("open", "high", "low", "close"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d.dropna(subset=["close"])


def minute(sym: str, period: str) -> pd.DataFrame:
    """新浪分钟线。period 取 1/5/15/30/60。"""
    raw = ak.stock_zh_a_minute(symbol=sym, period=period, adjust="qfq")
    return _bars(raw)


def daily(sym: str) -> pd.DataFrame:
    raw = ak.stock_zh_a_daily(symbol=sym, start_date="19900101", end_date="20991231", adjust="qfq")
    return _bars(raw)


def tick5s(sym: str) -> pd.DataFrame:
    """当日分笔按 5 秒聚合。集合竞价与上下午分开，不跨段。"""
    raw = ak.stock_zh_a_tick_tx_js(symbol=sym)
    day = pd.Timestamp.now().normalize()          # 分笔只有当天，时间串补上日期
    t = day + pd.to_timedelta(raw["成交时间"].astype(str))
    px = pd.to_numeric(raw["成交价格"], errors="coerce")
    vol = pd.to_numeric(raw["成交量"], errors="coerce")
    d = pd.DataFrame({"t": t, "close": px, "volume": vol}).dropna()
    d = d.set_index("t")
    # 上午 9:25–11:30、下午 13:00–15:00 各成一段，段内按 5 秒切
    seg = np.where(d.index.hour < 12, 0, 1)
    key = pd.Series(seg, index=d.index)
    frames = []
    for _, g in d.groupby(key):
        agg = g.resample("5s").agg(
            open=("close", "first"), high=("close", "max"),
            low=("close", "min"), close=("close", "last"), volume=("volume", "sum"),
        ).dropna(subset=["close"])
        frames.append(agg)
    out = pd.concat(frames).sort_index()
    out.index.name = "date"
    return out


# 每一档都从「最接近目标、又能拿到最多根数」的原始周期合成。
# 新浪分钟线固定给 1970 根，所以原始周期越接近目标，合成后根数越多。
PERIODS = [
    ("5秒",  lambda s: tick5s(s)),                    # 当日分笔聚合
    ("4分",  lambda s: to_bars(minute(s, "1"), 4)),   # 1970/4  = 492
    ("15分", lambda s: to_bars(minute(s, "5"), 3)),   # 1970/3  = 656
    ("1时",  lambda s: to_bars(minute(s, "15"), 4)),  # 1970/4  = 492
    ("4时",  lambda s: to_bars(minute(s, "60"), 4)),  # 1970/4  = 492（= 1 个交易日）
    ("4天",  lambda s: to_bars(daily(s), 4)),
    ("16天", lambda s: to_bars(daily(s), 16)),
]


def run(sym: str):
    print(f"{sym}   N=1\n")
    print(f"{'周期':6s} {'根数':>7s} {'区间':>25s} " +
          "  ".join(f"{g:>10s}" for g in bs.GROUP_ORDER))
    print("-" * 96)
    for name, fn in PERIODS:
        t0 = time.time()
        try:
            df = fn(sym)
        except Exception as e:  # noqa: BLE001
            print(f"{name:6s} 取数失败 {type(e).__name__}: {str(e)[:60]}")
            continue
        if len(df) < 5:
            print(f"{name:6s} 样本不足 {len(df)} 根")
            continue
        span = f"{df.index[0]:%Y-%m-%d %H:%M}~{df.index[-1]:%Y-%m-%d}"
        for set_ in ("第1组", "第2组", "第3组"):
            st = bs.analyze(df[["close"]], set_=set_)
            cells = []
            for g in bs.GROUP_ORDER:
                r = st[g]
                cells.append(f"{r.dir_txt}{'':1s}" if r.direction else "无方向")
            print(f"{name:6s} {len(df):>7d} {span:>25s} " +
                  "  ".join(f"{c:>10s}" for c in cells) + f"   [{set_}] {time.time()-t0:.1f}s")


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "sh600519")
