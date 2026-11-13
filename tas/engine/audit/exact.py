"""精确有理数：把价格当写出来的十进制数，用 Fraction 精确求平均、整数交叉相乘比较。

整条链路零舍入：MA 的平均是真分数，`F` 与 `S` 的比较是整数乘法，翻转计数是整数。
唯一的不精确来自输入的收盘价本身——`float` 读进来已经带误差，所以先转 `str` 再进
`Decimal`，恢复成「盘面上看到的那个数」。这样算出来的方向是数学真值。

只依赖标准库，用来给 ref.py 判真值。

移植说明：v10 基线 `tdx_quant/audit/exact.py` 的逐行移植，算法未改。
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from typing import List, Optional


def _q(x: float) -> Fraction:
    """浮点 → 它打印出来那个十进制数的精确分数。"""
    return Fraction(Decimal(repr(float(x))))


def ma(x: List[Fraction], n: int) -> List[Optional[Fraction]]:
    """MA(X,N)：精确算术平均，不足 N 根为 None。"""
    out: List[Optional[Fraction]] = []
    for i in range(len(x)):
        out.append(sum(x[i + 1 - n: i + 1]) / n if i + 1 >= n else None)
    return out


def run(close: List[float], p: int, N: float = 1.0) -> List[Optional[int]]:
    """跑一遍定义 §二，返回精确方向序列（+1 / -1 / 0）。"""
    k1, k2, k3 = int(round(p * N)), int(round(2 * p * N)), int(round(4 * p * N))
    if min(k1, k2, k3) < 1:
        raise ValueError(f"周期 {k1}/{k2}/{k3} 出现 0")

    # 一律走 _q：不能用 Fraction(float)，那取的是二进制精确值，不是盘面价
    q = [_q(v) for v in close]
    F, M, S = ma(q, k1), ma(q, k2), ma(q, k3)

    out: List[int] = []
    d = 0
    for f, m, s in zip(F, M, S):
        if f is not None and m is not None and s is not None:
            if f > s and m > s:
                d = 1
            elif f < s and m < s:
                d = -1
        out.append(d)
    return out


__all__ = ["run"]
