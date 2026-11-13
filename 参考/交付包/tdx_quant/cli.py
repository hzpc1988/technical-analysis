"""命令行：读行情 → 算一组的分型 / 笔 / 段 / 势 → 打印 / 导出。

只输出定义文档里有的东西：三线、方向、8 类、离差。

    python -m tdx_quant 600519
    python -m tdx_quant 600519 000001 600036 --html report.html
    python -m tdx_quant --scan A股宽基 --csv scan.csv
"""
from __future__ import annotations

import argparse
import sys
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from . import fenxingbiduanshi as bs
from .datafeed import DataFeed, MARKET_HINT, UNIVERSE, expand_universe


# ---------------------------------------------------------------------------
# 算
# ---------------------------------------------------------------------------
def collect(symbol: str, feed: DataFeed, start: str, end: Optional[str],
            N: float = 1.0, set_: str = "第1组") -> Dict:
    bar = feed.fetch(symbol, start=start, end=end)
    df = bar.df
    close = df["close"].to_numpy(dtype=float)
    return {
        "bar": bar,
        "df": df,
        "close": close,
        "N": N,
        "set": set_,
        "states": bs.analyze(df, N=N, set_=set_),
        "segs": {g: bs.segments(close, g, N, set_) for g in bs.GROUP_ORDER},
    }


def ma_table(it: Dict) -> pd.DataFrame:
    """本组分型 / 笔 / 段 / 势用到的 9 个周期，去重后升序。"""
    close = float(it["close"][-1])
    N = it["N"]
    spec = bs.GROUP_SETS[it["set"]]
    periods = sorted({int(round(spec[g] * k * N))
                      for g in bs.GROUP_ORDER for k in (1, 2, 4)})
    rows = []
    for n in periods:
        v = float(bs.ma(it["close"], n)[-1])
        ok = np.isfinite(v) and v != 0
        rows.append({"均线": f"MA{n}", "数值": v if np.isfinite(v) else np.nan,
                     "乖离%": (close / v - 1) * 100 if ok else np.nan})
    return pd.DataFrame(rows)


def group_table(it: Dict) -> pd.DataFrame:
    rows = []
    for g in bs.GROUP_ORDER:
        r = it["states"][g]
        rows.append({
            "组": g,
            "均线组": f"{r.p}/{2 * r.p}/{4 * r.p}",
            "类别": r.state_txt,
            "方向": r.dir_txt,
            "b": f"{r.b:+d}", "c": f"{r.c:+d}", "a": f"{r.a:+d}",
            "离差": round(r.dev, 2) if r.valid else np.nan,
            "离差和": round(r.sum_dev, 1) if r.valid else np.nan,
            "均离差": round(r.mean_dev, 2) if r.valid else np.nan,
            "动能": r.momentum,
            "本段": r.bars_since_flip,
            "翻转": r.flips,
        })
    return pd.DataFrame(rows)


def seg_table(it: Dict, last: int = 3) -> pd.DataFrame:
    rows = []
    idx = it["df"].index
    for g in bs.GROUP_ORDER:
        for _, r in it["segs"][g].tail(last).iterrows():
            rows.append({
                "组": g,
                "起始": idx[int(r["start"])].strftime("%Y-%m-%d"),
                "结束": idx[int(r["end"])].strftime("%Y-%m-%d"),
                "类别": r["label"],
                "根数": int(r["bars"]),
                "段内涨跌%": round(float(r["change"]), 2),
            })
    return pd.DataFrame(rows)


def scan_row(it: Dict) -> Dict:
    st = it["states"]
    dirs = [st[g].dir_txt for g in bs.GROUP_ORDER]
    mom = []
    for g in bs.GROUP_ORDER:
        r = st[g]
        mom.append("—" if not r.valid else
                   ("多" if r.direction > 0 else "空") +
                   ("增" if r.momentum == "增强" else "衰"))
    return {
        "代码": it["bar"].symbol,
        "市场": MARKET_HINT.get(it["bar"].market, it["bar"].market),
        "收盘": round(float(it["close"][-1]), 2),
        "分型": dirs[0], "笔": dirs[1], "段": dirs[2], "势": dirs[3],
        "均离差动能": "/".join(mom),
        "一致性": bs.resonance(st),
    }


# ---------------------------------------------------------------------------
# 打印
# ---------------------------------------------------------------------------
def _w(s: str, width: int) -> str:
    """按显示宽度补空格（中文算 2）。"""
    w = sum(2 if ord(ch) > 127 else 1 for ch in s)
    return s + " " * max(1, width - w)


def _rows(df: pd.DataFrame, cols: List[str], widths: List[int], indent: str = "  "):
    print(indent + "".join(_w(h, w) for h, w in zip(cols, widths)))
    print(indent + "-" * (sum(widths) + 2))
    for _, r in df.iterrows():
        cells = ["—" if pd.isna(r[c]) else str(r[c]) for c in cols]
        print(indent + "".join(_w(c, w) for c, w in zip(cells, widths)))


def print_detail(it: Dict):
    b = it["bar"]
    df = it["df"]
    print(f"\n{'=' * 78}")
    mkt = MARKET_HINT.get(b.market, b.market)
    print(f"  {b.symbol}  {b.name}  {mkt}  {df.index[-1]:%Y-%m-%d}   "
          f"收盘 {it['close'][-1]:.2f}   数据源 {b.source}")
    print(f"  样本 {df.index[0]:%Y-%m-%d} ~ {df.index[-1]:%Y-%m-%d}  {len(df)} 根")
    print(f"{'=' * 78}")

    print("\n【均线读数】")
    for _, r in ma_table(it).iterrows():
        val = "—" if pd.isna(r["数值"]) else f"{r['数值']:.4f}"
        dev = "—" if pd.isna(r["乖离%"]) else f"{r['乖离%']:.2f}%"
        print(f"  {r['均线']:8s} {val:>12s}   乖离 {dev:>8s}")

    sp = bs.GROUP_SETS[it["set"]]
    tail = " → ".join(f"{g} {sp[g]}/{2 * sp[g]}/{4 * sp[g]}" for g in bs.GROUP_ORDER)
    print(f"\n【分型/笔/段/势 方向与离差】{it['set']}：{tail}")
    cols = ["组", "均线组", "类别", "方向", "b", "c", "a",
            "离差", "离差和", "均离差", "动能", "本段", "翻转"]
    _rows(group_table(it), cols, [5, 12, 17, 7, 4, 4, 4, 10, 10, 10, 5, 5, 7])
    print(f"  方向一致性：{bs.resonance(it['states'])}")
    print("  b=F−S  c=M−S  a=F−M；离差=MAX/MIN−慢线；均离差升降=力度增强/衰减；"
          "边界态（有重合）不给离差")

    print("\n【8 类区间】各组最近 3 段")
    _rows(seg_table(it), ["组", "起始", "结束", "类别", "根数", "段内涨跌%"],
          [5, 12, 12, 17, 6, 10])


def print_scan(rows: List[Dict]):
    cols = ["代码", "市场", "收盘", "分型", "笔", "段", "势", "均离差动能", "一致性"]
    print()
    _rows(pd.DataFrame(rows)[cols], cols,
          [10, 10, 10, 7, 7, 7, 7, 19, 10])
    print(f"\n  共 {len(rows)} 个标的")


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------
def to_html(items: List[Dict], path: str):
    parts = ["<!doctype html><meta charset='utf-8'>",
             "<title>分型 / 笔 / 段 / 势</title>",
             "<style>body{font:14px/1.6 -apple-system,'Microsoft YaHei',sans-serif;"
             "margin:32px;color:#222}h1{font-size:20px}h2{font-size:16px;margin-top:32px;"
             "border-left:4px solid #c0392b;padding-left:8px}"
             "table{border-collapse:collapse;margin:8px 0}"
             "th,td{border:1px solid #ddd;padding:5px 10px;text-align:right}"
             "th{background:#f5f5f5;text-align:center}"
             "td:first-child,th:first-child{text-align:left}"
             ".note{color:#666;font-size:13px;margin:6px 0}</style>"]

    def tbl(df: pd.DataFrame) -> str:
        return df.to_html(index=False, border=0, na_rep="—")

    for it in items:
        b = it["bar"]
        title = b.symbol if b.name == b.symbol else f"{b.symbol} {b.name}"
        parts.append(f"<h1>{title} · {it['df'].index[-1]:%Y-%m-%d} · "
                     f"收盘 {it['close'][-1]:.2f}</h1>")
        parts.append(f"<div class='note'>样本 {it['df'].index[0]:%Y-%m-%d} ~ "
                     f"{it['df'].index[-1]:%Y-%m-%d}，{len(it['df'])} 根，"
                     f"数据源 {b.source}</div>")
        parts.append("<h2>均线读数</h2>" + tbl(ma_table(it).round(4)))
        parts.append("<h2>分型/笔/段/势 方向与离差</h2>" + tbl(group_table(it)))
        parts.append(f"<div class='note'>方向一致性：{bs.resonance(it['states'])}。"
                     f"b=F−S，c=M−S，a=F−M；离差 = MAX(快,中)−慢（向上）或 "
                     f"MIN(快,中)−慢（向下）；均离差 = 离差和 ÷ 本段根数。</div>")
        parts.append("<h2>8 类区间（最近 3 段）</h2>" + tbl(seg_table(it)))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(parts))
    print(f"[报告] {path}")


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="tdxq", description="分型/笔/段/势：常用均线组、3 组、方向、8 类、离差")
    ap.add_argument("symbols", nargs="*", help="代码，可多个")
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--N", type=float, default=1.0, help="均线倍率，定义里取 1")
    ap.add_argument("--set", dest="set_", default="第1组",
                    choices=list(bs.GROUP_SETS),
                    help="分型笔段势取哪一组：第1组 1/4/16/64，第2组 2/8/32/128，第3组 4/16/64/256")
    ap.add_argument("--scan", help=f"扫描分组：{', '.join(UNIVERSE)}")
    ap.add_argument("--spot", action="store_true", help="全市场当日快照（一次 5,579 只）")
    ap.add_argument("--csv", help="扫描结果写入 CSV")
    ap.add_argument("--html", help="详细报告写入 HTML")
    a = ap.parse_args(argv)

    feed = DataFeed()

    if a.spot:
        df = feed.spot()
        px = pd.to_numeric(df["涨跌幅"], errors="coerce")
        amt = pd.to_numeric(df["成交额"], errors="coerce")
        print(f"\n全市场快照   {len(df):,} 只   上涨 {(px > 0).sum():,}   "
              f"下跌 {(px < 0).sum():,}   平盘 {(px == 0).sum():,}")
        print(f"成交额合计 {amt.sum() / 1e8:,.0f} 亿")
        top = df.assign(成交额亿=(amt / 1e8).round(1)).nlargest(10, "成交额")
        print("\n成交额前 10：")
        _rows(top[["代码", "名称", "最新价", "涨跌幅", "成交额亿"]],
              ["代码", "名称", "最新价", "涨跌幅", "成交额亿"],
              [10, 12, 10, 9, 11])
        if a.csv:
            df.to_csv(a.csv, index=False, encoding="utf-8-sig")
            print(f"\n[CSV] {a.csv}")
        return 0

    if a.scan:
        syms = expand_universe([a.scan])
    elif a.symbols:
        syms = a.symbols
    else:
        ap.print_help()
        return 1

    items, rows = [], []
    for sym in syms:
        try:
            it = collect(sym, feed, a.start, a.end, a.N, a.set_)
        except Exception as e:  # noqa: BLE001
            print(f"[跳过] {sym}: {e}", file=sys.stderr)
            continue
        items.append(it)
        rows.append(scan_row(it))

    if len(items) > 1 or a.scan:
        print_scan(rows)
    if not a.scan:
        for it in items:
            print_detail(it)

    if a.csv:
        pd.DataFrame(rows).to_csv(a.csv, index=False, encoding="utf-8-sig")
        print(f"[CSV] {a.csv}")
    if a.html:
        to_html(items, a.html)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
