"""力度比较 · 背离（底背离）判断 —— 甲方通达信公式的逐行复刻。

公式来源（甲方提供，未自造）：

    DBL_1N := XXX_4N=-2 AND XXX_1N=-2 AND
              SUM_DEV_X_1N > LLV(IF(XXX_1N=-2, SUM_DEV_X_1N, 999999),
                                 BARSLAST(MA1_1N=HHV(MA1_1N, BARSLAST(XXX_4N=2 AND REF(XXX_4N,1)=-2)+1)
                                          AND XXX_4N=2))

    DBL_2N := 同式，子层 2N、父层 8N
    DBL_4N := 同式，子层 4N、父层 16N
    DBL_8N := 同式，子层 8N、父层 32N
    DBL_16N:= 同式，子层 16N、父层 64N

公式里注释掉的第二个条件（DEV_X 的 LLV 比较）**未启用**；本模块另给出
``dev_condition`` 序列，供需要时显式打开（``use_dev_condition=True``）。

变量映射（与 ``定义/分型笔段势-均线组-方向-力度.md`` 一致）：

    XXX_N        = 方向 direction（+1 向上 / −1 向下 / 0 无方向）；
                   公式写 ±2，是同一方向的另一种编码，这里按符号对齐（+2↔+1，−2↔−1）
    SUM_DEV_X_N  = dev_series(...)["SUM_DEV"]（离差和，随方向翻转重置）
    DEV_X_N      = dev_series(...)["DEV"]
    MA1_N        = 该组快线 F = MA(C, p·N)
    HHV / LLV / BARSLAST / REF / IF = 通达信标准函数，见下

**底背离判据（公式原义）**：父层与子层都向下；子层当前向下段的离差和，
大于自父层本轮上升段最高点以来的所有向下子段离差和的最小值（即当前下跌力度
比前一段更弱）。只看方向/离差，不含价格新低条件，也不做买卖建议。

已知边界：
- ``BARSLAST`` 从未成立时返回 NaN（不参与判断）；通达信无数据时行为不在本模块复现；
- ``LLV`` 的窗口 ``n<=0``（父层高点就是当根）视为无法比较，返回 NaN；
- 方向无值（0）的根按“条件不成立”处理；
- ``MA1`` 取快线 F；若甲方系统里 MA1 另有定义，请给出定义再对齐。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from .fenxingbiduanshi import direction, dev_series, lines_by_base

#: 公式覆盖的五对（子层, 父层）：1N→4N、2N→8N、4N→16N、8N→32N、16N→64N
DIVERGENCE_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("DBL_1N", ("1N", "4N")),
    ("DBL_2N", ("2N", "8N")),
    ("DBL_4N", ("4N", "16N")),
    ("DBL_8N", ("8N", "32N")),
    ("DBL_16N", ("16N", "64N")),
)
DIVERGENCE_LEVELS: Tuple[str, ...] = tuple(name for name, _ in DIVERGENCE_PAIRS)

_UP = 1
_DOWN = -1
_SENTINEL = 999999.0


# ---------------------------------------------------------------------------
# 通达信标准函数（逐行等价的小工具）
# ---------------------------------------------------------------------------
def tdx_ref(x: np.ndarray, n: int = 1) -> np.ndarray:
    """REF(X, n)：向前取 n 根；前 n 根为 NaN。"""
    arr = np.asarray(x, dtype=float)
    out = np.full(arr.size, np.nan)
    if n < arr.size:
        out[n:] = arr[:-n] if n > 0 else arr
    return out


def tdx_barslast(cond: Iterable[bool]) -> np.ndarray:
    """BARSLAST(COND)：最近一次成立到当前的根数（当根成立 = 0；从未成立 = NaN）。"""
    c = np.asarray(list(cond), dtype=bool)
    out = np.full(c.size, np.nan)
    last = -1
    for i, hit in enumerate(c):
        if hit:
            last = i
        if last >= 0:
            out[i] = i - last
    return out


def tdx_hhv(x: np.ndarray, n: Any) -> np.ndarray:
    """HHV(X, N)：最近 N 根（含当根）的最高值；N 为数组时逐根取窗口。"""
    return _rolling(np.asarray(x, dtype=float), n, np.nanmax)


def tdx_llv(x: np.ndarray, n: Any) -> np.ndarray:
    """LLV(X, N)：最近 N 根（含当根）的最低值；N 为数组时逐根取窗口。"""
    return _rolling(np.asarray(x, dtype=float), n, np.nanmin)


def _rolling(x: np.ndarray, n: Any, fn) -> np.ndarray:
    arr = np.asarray(x, dtype=float)
    if np.isscalar(n) or n is None:
        windows = np.full(arr.size, np.nan if n is None else float(n))
    else:
        windows = np.asarray(n, dtype=float)
        if windows.size != arr.size:
            raise ValueError(f"窗口长度与数据不一致：{windows.size} vs {arr.size}")
    out = np.full(arr.size, np.nan)
    for i in range(arr.size):
        w = windows[i]
        if not np.isfinite(w) or w <= 0:
            continue
        start = max(0, i - int(w) + 1)
        window = arr[start:i + 1]
        finite = window[np.isfinite(window)]
        if finite.size:
            out[i] = float(fn(finite))
    return out


def tdx_if(cond: np.ndarray, a: Any, b: Any) -> np.ndarray:
    """IF(COND, A, B) 的逐元素实现。"""
    return np.where(np.asarray(cond, dtype=bool), a, b)


# ---------------------------------------------------------------------------
# 单组准备：方向 / 离差 / 快线（MA1）
# ---------------------------------------------------------------------------
def _group_series(close: np.ndarray, base: str, N: float) -> Dict[str, np.ndarray]:
    b = int(base.replace("N", ""))
    f, m, s = lines_by_base(close, b, N=N)
    d = direction(f, m, s)
    dv = dev_series(f, m, s, d)
    return {"f": f, "m": m, "s": s, "direction": d, "sum_dev": dv["SUM_DEV"], "dev": dv["DEV"]}


def _prepare(close: np.ndarray, N: float) -> Dict[str, Dict[str, np.ndarray]]:
    bases = sorted({int(base.replace("N", "")) for _, pair in DIVERGENCE_PAIRS for base in pair})
    return {f"{b}N": _group_series(close, f"{b}N", N) for b in bases}


# ---------------------------------------------------------------------------
# 公式逐行实现
# ---------------------------------------------------------------------------
def _pair_series(child: Dict[str, np.ndarray], parent: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """一对（子层, 父层）的 DBL 条件与中间量。"""
    cd = child["direction"]
    pd = parent["direction"]
    cf = child["f"]
    sum_dev = child["sum_dev"]
    dev = child["dev"]

    # BARSLAST(XXX_4N=2 AND REF(XXX_4N,1)=-2) + 1：父层由下转上起，至今根数（含当根）
    parent_up_flip = (pd == _UP) & (tdx_ref(pd, 1) == _DOWN)
    bars_since_up = tdx_barslast(parent_up_flip) + 1.0

    # MA1_1N = HHV(MA1_1N, BARSLAST(...)+1) AND XXX_4N=2：父层本轮上升段内快线最高点
    ma1_high = tdx_hhv(cf, bars_since_up)
    parent_peak = (cf == ma1_high) & (pd == _UP)
    bars_since_peak = tdx_barslast(parent_peak)

    # LLV(IF(XXX_1N=-2, SUM_DEV_X_1N, 999999), BARSLAST(peak))
    sum_cond = tdx_if(cd == _DOWN, sum_dev, _SENTINEL)
    prior_low = tdx_llv(sum_cond, bars_since_peak)

    # 原公式：父层向下 AND 子层向下 AND 当前子层向下段离差和 > 父层高点以来向下子段离差和的最小值
    dbl = (pd == _DOWN) & (cd == _DOWN) & (sum_dev > prior_low)
    dbl = np.where(np.isfinite(prior_low) & np.isfinite(sum_dev), dbl, False).astype(bool)

    # 注释掉的第二条件（DEV 的 LLV 比较）单独给出，不参与主判断
    dev_cond = tdx_if(cd == _DOWN, dev, _SENTINEL)
    prior_dev_low = tdx_llv(dev_cond, bars_since_peak)
    dev_dbl = (pd == _DOWN) & (cd == _DOWN) & (dev > prior_dev_low)
    dev_dbl = np.where(np.isfinite(prior_dev_low) & np.isfinite(dev), dev_dbl, False).astype(bool)

    return {
        "dbl": dbl,
        "dev_dbl": dev_dbl,
        "bars_since_up_flip": bars_since_up,
        "bars_since_parent_peak": bars_since_peak,
        "parent_ma1_high": ma1_high,
        "child_prior_sum_dev_low": prior_low,
        "child_prior_dev_low": prior_dev_low,
        "child_sum_dev": sum_dev,
    }


def series(close: Iterable[float], N: float = 1.0, *, use_dev_condition: bool = False) -> Dict[str, Dict[str, np.ndarray]]:
    """逐根计算五档底背离；返回 {级别: {序列...}}。"""
    arr = np.asarray(list(close), dtype=float)
    groups = _prepare(arr, float(N))
    out: Dict[str, Dict[str, np.ndarray]] = {}
    for name, (child_base, parent_base) in DIVERGENCE_PAIRS:
        pair = _pair_series(groups[child_base], groups[parent_base])
        key = "dev_dbl" if use_dev_condition else "dbl"
        out[name] = {"active": pair[key], **pair, "child_group": child_base, "parent_group": parent_base}
    return out


# ---------------------------------------------------------------------------
# 读数（最后一根）
# ---------------------------------------------------------------------------
def analyze(df: pd.DataFrame, N: float = 1.0, *, use_dev_condition: bool = False) -> Dict[str, Any]:
    """按甲方公式给出最后一根的底背离判断。

    返回 ``levels`` / ``active`` / ``any`` / ``assumptions`` 等；数值口径见模块 docstring。
    """
    close = np.asarray(df["close"].to_numpy(dtype=float))
    all_series = series(close, N=N, use_dev_condition=use_dev_condition)
    i = len(close) - 1
    levels: Dict[str, Any] = {}
    active: List[str] = []
    for name in DIVERGENCE_LEVELS:
        item = all_series[name]
        hit = bool(item["active"][i]) if i >= 0 else False
        levels[name] = {
            "child_group": item["child_group"],
            "parent_group": item["parent_group"],
            "active": hit,
            "child_sum_dev": _finite(item["child_sum_dev"][i]),
            "prior_sum_dev_low": _finite(item["child_prior_sum_dev_low"][i]),
            "bars_since_parent_peak": _int_or_none(item["bars_since_parent_peak"][i]),
            "bars_since_parent_up_flip": _int_or_none(item["bars_since_up_flip"][i]),
            "child_prior_dev_low": _finite(item["child_prior_dev_low"][i]),
            "active_with_dev_condition": bool(item["dev_dbl"][i]) if i >= 0 else False,
        }
        if hit:
            active.append(name)
    return {
        "direction": "bottom",  # 公式只给了底背离（DBL）；顶背离公式待甲方提供后再对齐
        "use_dev_condition": bool(use_dev_condition),
        "levels": levels,
        "active": active,
        "any": bool(active),
        "assumptions": [
            "XXX=方向：+2/向上↔+1，−2/向下↔−1（同一方向的编码映射）",
            "MA1=该组快线 F=MA(C,p·N)",
            "SUM_DEV=离差和（随方向翻转重置）",
            "原公式注释掉的 DEV 第二条件默认未启用，可由 use_dev_condition=True 打开",
            "只判断底背离；顶背离公式未提供，未自造",
        ],
    }


def _finite(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _int_or_none(x: Any) -> Optional[int]:
    v = _finite(x)
    return None if v is None else int(v)


__all__ = [
    "DIVERGENCE_PAIRS",
    "DIVERGENCE_LEVELS",
    "tdx_ref",
    "tdx_barslast",
    "tdx_hhv",
    "tdx_llv",
    "tdx_if",
    "series",
    "analyze",
]
