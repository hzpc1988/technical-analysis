"""均线。

分型 / 笔 / 段 / 势 共用这一个函数，窗口由调用方给。
样本不足 N 根时返回 NaN（通达信口径），不拿已有样本凑数：
否则 MA(C,256)、MA(C,512)、MA(C,1024) 在开头会给出同一个值，三线假重合。

口径与 v10 基线 `tdx_quant/indicators.py` 逐行一致，移植时未改任何算法。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _as_arr(x) -> np.ndarray:
    """把 numpy / pandas / 类数组统一成 float ndarray。"""
    if isinstance(x, np.ndarray):
        return x.astype(float, copy=False)
    if isinstance(x, (pd.Series, pd.Index)):
        return x.to_numpy(dtype=float)
    return np.asarray(x, dtype=float)


def ma(x, n) -> np.ndarray:
    """MA(X, N)：简单移动平均。N<=0 → NULL；样本不足 N 根 → NULL（通达信口径）。

    前 N−1 根一律为 NaN，不会拿「已有样本」凑一个值。
    `n` 可以是标量，也可以是与 `x` 等长的数组（基线行为原样保留）：
    数组时逐位置使用各自的窗口，窗口小于 1 的位置为 NaN。
    """
    a = _as_arr(x)
    nn = _as_arr(n)
    if np.ndim(nn) == 0:
        nn = np.full(a.size, float(nn))
    s = pd.Series(a)
    out = np.full(a.size, np.nan)
    ks = np.where(np.isnan(nn), 0, np.floor(nn)).astype(int)
    for k in np.unique(ks):
        if k <= 0:
            continue
        r = s.rolling(k, min_periods=k).mean().to_numpy()
        out[ks == k] = r[ks == k]
    return out


__all__ = ["ma"]
