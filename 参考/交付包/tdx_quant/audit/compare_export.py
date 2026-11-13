"""拿通达信导出的结果做软件级对拍。

通达信里加一个副图指标，把方向和离差打出来，导成 CSV：

    {公式}
    D: VALUEWHEN((F>S) AND (M>S) OR (F<S) AND (M<S), IF((F>S) AND (M>S),1,-1));

导出「日期、D」两列即可（有 DEV 列更好）。然后：

    python audit/compare_export.py 通达信导出.csv 600519 --set 第1组 --col-d D

CSV 首行可以是列名，也可以是通达信那种带中文的标题行，脚本自己找表头。
日期列支持 `2026-11-12`、`2026/11/12`、`20261112`。

注意通达信导出的日期顺序通常是倒序，脚本会自己排。
"""
from __future__ import annotations

import sys
import warnings

warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd

from tdx_quant import fenxingbiduanshi as bs
from tdx_quant.datafeed import DataFeed


def load(path: str, col_d: str) -> pd.Series:
    raw = None
    for skip in range(0, 6):
        try:
            t = pd.read_csv(path, skiprows=skip, encoding="utf-8-sig")
            if t.shape[1] >= 2 and col_d in t.columns:
                raw = t
                break
        except Exception:  # noqa: BLE001
            continue
    if raw is None:
        raise SystemExit(f"读不出 {path}：前 6 行里找不到含「{col_d}」的表头")

    dcol = raw.columns[0]
    idx = pd.to_datetime(raw[dcol].astype(str).str.replace("/", "-"), errors="coerce")
    s = pd.Series(pd.to_numeric(raw[col_d], errors="coerce").to_numpy(), index=idx).dropna()
    return s.sort_index()


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    path, sym = sys.argv[1], sys.argv[2]
    set_ = "第1组"
    col_d = "D"
    group = "势"
    for i, a in enumerate(sys.argv):
        if a == "--set":
            set_ = sys.argv[i + 1]
        if a == "--col-d":
            col_d = sys.argv[i + 1]
        if a == "--group":
            group = sys.argv[i + 1]

    mine = load(path, col_d)
    bar = DataFeed().fetch(sym, start=str(mine.index[0].date()))
    px = bar.df["close"]

    common = px.index.intersection(mine.index)
    if common.size == 0:
        raise SystemExit("日期一根都对不上，检查导出文件的日期格式")

    c = px.loc[common].to_numpy(dtype=float)
    f, m, s = bs.lines(c, group, set_=set_)
    d = bs.direction(f, m, s).astype(int)
    ref = mine.loc[common].to_numpy(dtype=int)

    bad = np.where(d != ref)[0]
    print(f"{sym}  {set_} {group}  对齐 {common.size} 根，"
          f"{common[0]:%Y-%m-%d} ~ {common[-1]:%Y-%m-%d}")
    print(f"方向不同 {bad.size} 根" + ("" if bad.size else "  ← 逐根一致"))
    for i in bad[:20]:
        f_, m_, s_ = float(f[i]), float(m[i]), float(s[i])
        print(f"  {common[i]:%Y-%m-%d}  通达信 {ref[i]:+d}  本实现 {d[i]:+d}  "
              f"F={f_:.6f} M={m_:.6f} S={s_:.6f}")


if __name__ == "__main__":
    main()
