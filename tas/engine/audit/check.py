"""对拍：三路互证，两条命令入口。

    python -m tas.engine.audit.check ref   --data-dir <目录>   # 主实现 vs 公式直译（逐根）
    python -m tas.engine.audit.check exact --data-dir <目录>   # 公式直译 vs 精确有理数（真值）
    python -m tas.engine.audit.check ref   --demo              # 无数据时用确定性合成序列自检

三路的分工：

    主实现      tas/engine/fenxingbiduanshi.py   numpy / pandas，生产用
    公式直译    ref.py                           一行公式对一行 Python，均线用 math.fsum
    精确有理数  exact.py                         十进制当分数，整数交叉相乘比较

ref 的模式证明「主实现与公式语义一致」；exact 的模式证明「公式直译与数学真值
一致」。两路合起来，主实现的偏差只可能来自浮点，不来自逻辑。

移植说明：v10 基线 `tdx_quant/audit/check.py` 的适配版。原版把数据目录写死在
`CACHE` 常量里、用多进程扫 parquet；本版改为命令行显式传目录（或 `--demo`），
并把逐根比对抽成可复用的纯函数 `compare_ref` / `compare_exact`，供测试直接调用。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from .. import fenxingbiduanshi as bs
from . import exact, ref

#: 三组均线组（定义 §一）。
SETS = ("第1组", "第2组", "第3组")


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
    """两个序列逐项比较，返回超出容差的项数。"""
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
def compare_ref(close: Sequence[float], N: float = 1.0,
                sets: Sequence[str] = SETS) -> Dict[str, Dict[str, int]]:
    """逐根比较主实现与公式直译，按层累计差异计数（全部为 0 才算通过）。"""
    c = np.asarray(close, dtype=float)
    out: Dict[str, Dict[str, int]] = {
        g: {"n": 0, "d_diff": 0, "starts": 0, "sum_diff": 0, "mean_diff": 0,
            "f_diff": 0, "s_diff": 0}
        for g in bs.GROUP_ORDER
    }
    for set_ in sets:
        for g in bs.GROUP_ORDER:
            p = bs.GROUP_SETS[set_][g]
            need = int(round(4 * p * N))
            if need > c.size:
                continue
            t = ref.run(c.tolist(), p, N=N)
            f, m, s = bs.lines(c, g, N, set_=set_)
            d = bs.direction(f, m, s)
            dv = bs.dev_series(f, m, s, d)

            # 差异段起点：方向不同的那根的上一根
            starts = sum(1 for i in range(1, c.size)
                         if d[i] != t["D"][i] and d[i - 1] == t["D"][i - 1])
            r = out[g]
            r["n"] += max(1, c.size - need + 1)
            r["d_diff"] += _n_ne(d.tolist(), t["D"], 0)          # 方向是 -1/0/+1，严格比
            r["starts"] += starts + (1 if d[0] != t["D"][0] else 0)
            r["sum_diff"] += _n_ne(dv["SUM_DEV"].tolist(), t["SUM_DEV"], bs.REL_EPS)
            r["mean_diff"] += _n_ne(dv["MEAN_DEV"].tolist(), t["MEAN_DEV"], bs.REL_EPS)
            r["f_diff"] += _n_badf(f, t["F"])
            r["s_diff"] += _n_badf(s, t["S"])
    return out


# ---------------------------------------------------------------------------
# 模式二：公式直译 vs 精确有理数
# ---------------------------------------------------------------------------
def compare_exact(close: Sequence[float], N: float = 1.0, dec: int = 200,
                  sets: Sequence[str] = SETS) -> Dict[str, Dict[str, int]]:
    """真值直接跑整个窗口，只比最后 dec 根（Fraction 慢，但窗口内无子窗口衔接问题）。"""
    c = np.asarray(close, dtype=float)
    # 盘面上的十进制数，两路同前提
    q = [float(repr(v)) for v in c.tolist()]
    out: Dict[str, Dict[str, int]] = {
        g: {"n": 0, "d_diff": 0} for g in bs.GROUP_ORDER
    }
    for set_ in sets:
        for g in bs.GROUP_ORDER:
            p = bs.GROUP_SETS[set_][g]
            need = int(round(4 * p * N))
            if need > c.size:
                continue
            n = min(dec, c.size - need)
            if n <= 0:
                continue
            lo = c.size - n
            t = ref.run(q, p, N=N)
            d_true = exact.run(q, p, N=N)
            r = out[g]
            r["n"] += n
            r["d_diff"] += sum(1 for i in range(lo, c.size) if d_true[i] != t["D"][i])
    return out


# ---------------------------------------------------------------------------
# 数据装载（仅命令行用；纯函数不读文件）
# ---------------------------------------------------------------------------
def _close_from_file(path: Path) -> Optional[np.ndarray]:
    try:
        if path.suffix.lower() in (".parquet", ".parq"):
            df = pd.read_parquet(path)
        elif path.suffix.lower() in (".csv", ".txt"):
            df = pd.read_csv(path)
        else:
            return None
        if "close" not in df.columns:
            return None
        c = df["close"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 - 坏文件跳过，不中断整批
        return None
    if c.size < 400 or not np.isfinite(c).all() or (c <= 0).any():
        return None
    return c


def _files(data_dir: str, n: int) -> List[Path]:
    root = Path(data_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"数据目录不存在：{root}")
    fs = sorted([p for p in root.iterdir()
                 if p.is_file() and p.suffix.lower() in (".parquet", ".parq", ".csv", ".txt")])
    if n and n < len(fs):
        step = len(fs) / n
        fs = [fs[int(i * step)] for i in range(n)]
    return fs


def _demo_close(n: int = 400, seed: int = 20260101) -> np.ndarray:
    """确定性合成收盘价，供 `--demo` 离线自检（不联网、不读文件）。"""
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0, 0.012, n)
    return 100.0 * np.exp(np.cumsum(np.clip(rets, -0.09, 0.09)))


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------
def _print_table(mode: str, agg: Dict[str, Dict[str, int]]) -> None:
    if mode == "ref":
        print(f"\n{'项':4s}{'根数':>11s}{'方向差':>8s}{'差异段':>8s}"
              f"{'离差和差':>9s}{'均离差差':>9s}{'三线差':>8s}")
        for g in bs.GROUP_ORDER:
            v = agg[g]
            print(f"{g:4s}{v['n']:>11,}{v['d_diff']:>8,}{v['starts']:>8,}"
                  f"{v['sum_diff']:>9,}{v['mean_diff']:>9,}{v['f_diff'] + v['s_diff']:>8,}")
    else:
        print(f"\n{'项':4s}{'根数':>10s}{'方向差':>8s}{'占比':>9s}")
        for g in bs.GROUP_ORDER:
            v = agg[g]
            pct = 100.0 * v["d_diff"] / v["n"] if v["n"] else 0.0
            print(f"{g:4s}{v['n']:>10,}{v['d_diff']:>8,}{pct:>8.3f}%")


def _merge(parts: List[Dict[str, Dict[str, int]]]) -> Dict[str, Dict[str, int]]:
    agg: Dict[str, Dict[str, int]] = {}
    for r in parts:
        for g, v in r.items():
            cur = agg.setdefault(g, {k: 0 for k in v})
            for k, e in v.items():
                cur[k] += int(e)
    return agg


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tas.engine.audit.check")
    ap.add_argument("mode", choices=("ref", "exact"), help="ref=主实现 vs 直译；exact=直译 vs 精确值")
    ap.add_argument("--data-dir", default="", help="行情目录（*.parquet / *.csv，需含 close 列）")
    ap.add_argument("--demo", action="store_true", help="不读文件，用确定性合成序列自检")
    ap.add_argument("--n", type=int, default=300, help="抽样标的数，0 为全部")
    ap.add_argument("--tail", type=int, default=800, help="只比每只标的最后 N 根")
    ap.add_argument("--dec", type=int, default=200, help="精确模式每只标的末 N 根")
    a = ap.parse_args(argv)

    closes: List[np.ndarray] = []
    if a.demo:
        closes = [_demo_close()]
        print("demo：1 个合成标的", flush=True)
    elif a.data_dir:
        fs = _files(a.data_dir, a.n)
        for fp in fs:
            c = _close_from_file(fp)
            if c is not None:
                closes.append(c[-a.tail:] if a.tail else c)
        print(f"{a.mode}：{len(closes)} 个标的", flush=True)
    else:
        print("需要 --data-dir 或 --demo", file=sys.stderr)
        return 2

    if not closes:
        print("没有可用标的", file=sys.stderr)
        return 2

    parts = []
    for c in closes:
        if a.mode == "ref":
            parts.append(compare_ref(c))
        else:
            parts.append(compare_exact(c, dec=a.dec))
    agg = _merge(parts)
    _print_table(a.mode, agg)

    if a.mode == "ref":
        bad = sum(v["d_diff"] + v["starts"] + v["sum_diff"] + v["mean_diff"]
                  + v["f_diff"] + v["s_diff"] for v in agg.values())
    else:
        bad = sum(v["d_diff"] for v in agg.values())
    print(f"\n合计差异：{bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
