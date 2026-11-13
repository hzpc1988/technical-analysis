"""对拍：三路互证，两条命令入口。

    python -m tdx_quant.audit.check ref     # 主实现 vs 公式直译（逐根）
    python -m tdx_quant.audit.check exact   # 公式直译 vs 精确有理数（真值）

三路的分工：

    主实现      fenxingbiduanshi.py   numpy / pandas，生产用
    公式直译    ref.py                一行公式对一行 Python，均线用 math.fsum
    精确有理数  exact.py              十进制当分数，整数交叉相乘比较

ref 的模式证明「主实现与公式语义一致」；exact 的模式证明「公式直译与数学真值
一致」。两路合起来，主实现的偏差只可能来自浮点，不来自逻辑。
"""
from __future__ import annotations

import argparse
import glob
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from tdx_quant import fenxingbiduanshi as bs
from . import exact, ref

CACHE = "/root/.codebuddy/artifact/2f8a7d30-9c21-4f0b-1d67-ef54358b8000/cache_all"
SETS = ("第1组", "第2组", "第3组")


def _files(n: int) -> list[str]:
    fs = sorted(glob.glob(f"{CACHE}/*.parquet"))
    if n and n < len(fs):
        step = len(fs) / n
        fs = [fs[int(i * step)] for i in range(n)]
    return fs


def _close(fp: str, tail: int | None) -> np.ndarray | None:
    try:
        c = pd.read_parquet(fp)["close"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001
        return None
    if c.size < 400 or not np.isfinite(c).all() or (c <= 0).any():
        return None
    return c[-tail:] if tail else c


def _eq(x, y, eps: float) -> bool:
    """两个浮点的差异是否在容差内；None 与 NaN 视为相等。"""
    if x is None or y is None:
        xn = x is None or (isinstance(x, float) and x != x)
        yn = y is None or (isinstance(y, float) and y != y)
        return xn and yn
    if x != x or y != y:
        return x != x and y != y
    return abs(x - y) <= eps * max(abs(x), abs(y), 1e-12)


def _n_ne(a, b, eps: float) -> int:
    return sum(0 if _eq(x, y, eps) else 1 for x, y in zip(a, b))


def _n_badf(a: np.ndarray, b) -> int:
    """两条均线的差异根数。数学相等、仅末位舍入不同算一致。"""
    n = 0
    for x, y in zip(a, b):
        if not np.isfinite(x) or y is None:
            if not (not np.isfinite(x) and y is None):
                n += 1
        elif not _eq(float(x), y, bs.REL_EPS):
            n += 1
    return n


# ---------------------------------------------------------------------------
# 模式一：主实现 vs 公式直译
# ---------------------------------------------------------------------------
def _cmp_ref(fp: str, tail: int) -> dict:
    c = _close(fp, tail)
    if c is None:
        return {}
    out: dict[str, list[int]] = {}
    for set_ in SETS:
        for g in bs.GROUP_ORDER:
            p = bs.GROUP_SETS[set_][g]
            if 4 * p > c.size:
                continue
            t = ref.run(c.tolist(), p)
            f, m, s = bs.lines(c, g, set_=set_)
            d = bs.direction(f, m, s)
            dv = bs.dev_series(f, m, s, d)

            # 差异段起点：方向不同的那根的上一根
            starts = sum(1 for i in range(1, c.size)
                         if d[i] != t["D"][i] and d[i - 1] == t["D"][i - 1])
            r = out.setdefault(g, [0, 0, 0, 0, 0, 0])
            r[0] += max(1, c.size - 4 * p + 1)
            r[1] += _n_ne(d.tolist(), t["D"], 0)          # 方向是 -1/0/+1，严格比
            r[2] += starts + (1 if d[0] != t["D"][0] else 0)
            r[3] += _n_ne(dv["SUM_DEV"].tolist(), t["SUM_DEV"], bs.REL_EPS)
            r[4] += _n_ne(dv["MEAN_DEV"].tolist(), t["MEAN_DEV"], bs.REL_EPS)
            r[5] += _n_badf(f, t["F"]) + _n_badf(s, t["S"])
    return out


# ---------------------------------------------------------------------------
# 模式二：公式直译 vs 精确有理数
# ---------------------------------------------------------------------------
def _cmp_exact(fp: str, tail: int, dec: int) -> dict:
    """真值直接跑整个 tail 窗口，只比最后 dec 根。

    Fraction 慢，但 800 根以内可以接受；整窗跑完就没有子窗口衔接问题。
    """
    c = _close(fp, tail)
    if c is None:
        return {}
    q = [float(repr(v)) for v in c.tolist()]      # 盘面上的十进制数，两路同前提
    out: dict[str, list[int]] = {}
    for set_ in SETS:
        for g in bs.GROUP_ORDER:
            p = bs.GROUP_SETS[set_][g]
            if 4 * p > c.size:
                continue
            n = min(dec, c.size - 4 * p)
            if n <= 0:
                continue
            lo = c.size - n
            t = ref.run(q, p)
            d_true = exact.run(q, p)
            r = out.setdefault(g, [0, 0])
            r[0] += n
            r[1] += sum(1 for i in range(lo, c.size) if d_true[i] != t["D"][i])
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tdx_quant.audit.check")
    ap.add_argument("mode", choices=("ref", "exact"))
    ap.add_argument("--n", type=int, default=300, help="抽样标的数，0 为全部")
    ap.add_argument("--tail", type=int, default=800, help="只比每只标的最后 N 根")
    ap.add_argument("--dec", type=int, default=200, help="精确模式每只标的末 N 根")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args(argv)

    fs = _files(a.n)
    print(f"{a.mode}：{len(fs)} 个标的", flush=True)
    agg: dict[str, list[int]] = {}
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        if a.mode == "ref":
            it = ex.map(_cmp_ref, fs, [a.tail] * len(fs), chunksize=4)
        else:
            it = ex.map(_cmp_exact, fs, [a.tail] * len(fs), [a.dec] * len(fs), chunksize=4)
        for r in it:
            for g, v in r.items():
                x = agg.setdefault(g, [0] * len(v))
                for i, e in enumerate(v):
                    x[i] += e

    if a.mode == "ref":
        print(f"\n{'项':4s}{'根数':>11s}{'方向差':>8s}{'差异段':>8s}{'离差和差':>9s}{'均离差差':>9s}{'三线差':>8s}")
        for g in bs.GROUP_ORDER:
            v = agg.get(g, [0] * 6)
            print(f"{g:4s}{v[0]:>11,}{v[1]:>8,}{v[2]:>8,}{v[3]:>9,}{v[4]:>9,}{v[5]:>8,}")
        bad = sum(v[1] + v[2] + v[3] + v[4] + v[5] for v in agg.values())
    else:
        print(f"\n{'项':4s}{'根数':>10s}{'方向差':>8s}{'占比':>9s}")
        for g in bs.GROUP_ORDER:
            v = agg.get(g, [0, 0])
            pct = 100.0 * v[1] / v[0] if v[0] else 0.0
            print(f"{g:4s}{v[0]:>10,}{v[1]:>8,}{pct:>8.3f}%")
        bad = sum(v[1] for v in agg.values())
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
