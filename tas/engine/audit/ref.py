"""公式直译：一行公式对一行 Python，给主实现和精确有理数当参照。

刻意不复用 `tas.engine` 的任何函数（除本模块自己的 import），也不做向量化：
边界按通达信文档的通行解释处理，每个不确定处都在下面注明。

    UP := (F > S) AND (M > S);
    DN := (F < S) AND (M < S);
    D  := VALUEWHEN(UP OR DN, IF(UP, 1, -1));

    DEV      := IF(D > 0, MAX(F,M) - S, MIN(F,M) - S);
    W        := BARSLAST(D <> REF(D,1));
    SUM_DEV  := SUM(DEV, W);
    MEAN_DEV := SUM_DEV / W;

几处原式没写明的边界，按通达信常见行为取：
1. VALUEWHEN 条件从未成立时返回 None，对应「D 尚未定方向」。
2. W 取本段根数（BARSLAST + 1），与定义 §三 一致。`plus_one=False` 退回原式
   （BARSLAST 本身，少 1 根，每段头一根不进和）。
3. 均线样本不足不取值，与通达信 MA 一致。

移植说明：v10 基线 `tdx_quant/audit/ref.py` 的逐行移植，只调整了模块文档与类型注释，
算法与容差判定一字未改。
"""
from __future__ import annotations

from typing import List, Optional


def ma(x: List[float], n: int) -> List[Optional[float]]:
    """MA(X,N)：最近 N 根的算术平均；不足 N 根返回 None。

    用 math.fsum 精确求和。累加再减的写法每根带 1e-11 量级误差，会污染
    DEV 和 SUM，对拍时说不清是「实现不同」还是「浮点噪声」。
    """
    from math import fsum
    out: List[Optional[float]] = []
    for i in range(len(x)):
        out.append(fsum(x[i + 1 - n: i + 1]) / n if i + 1 >= n else None)
    return out


def ref(x: List, k: int = 1) -> List:
    """REF(X,K)：K 根前的值，不足时为 None。"""
    return [None if i < k else x[i - k] for i in range(len(x))]


def if_(cond: bool, a, b):
    """IF(COND,A,B)：通达信的条件取值。"""
    return a if cond else b


def valuewhen(cond: List[bool], x: List) -> List:
    """VALUEWHEN(COND,X)：COND 为真时取 X，否则沿用上一次；从未真过为 None。"""
    out: List[Optional[float]] = []
    last = None
    for c, v in zip(cond, x):
        if c:
            last = v
        out.append(last)
    return out


def barslast(cond: List[bool]) -> List[int]:
    """通达信基线适配器：从未成立返回 0；生产代码不用这个默认语义。"""
    """BARSLAST(COND)：距上一次 COND 为真的根数；当根真为 0；从未真过为 0。"""
    out: List[int] = []
    last = None
    for i, c in enumerate(cond):
        if c:
            last = i
        out.append(0 if last is None else i - last)
    return out


def sum_n(x: List[Optional[float]], n: int) -> Optional[float]:
    """SUM(X,N)：最近 N 根的和。N<=0 时按通达信返回无效。"""
    if n <= 0:
        return None
    tail = x[-n:]
    if any(v is None for v in tail):
        return None
    from math import fsum
    return float(fsum(tail))


def cmp_(x: Optional[float], y: Optional[float], eps: float) -> int:
    """判等：两侧都有值才比，差值在 eps 相对容差内记 0。缺值为 None。"""
    if x is None or y is None:
        return 0
    e = eps * max(abs(y), 1e-12)
    return 1 if x - y > e else (-1 if x - y < -e else 0)


def run(close: List[float], p: int, N: float = 1.0, plus_one: bool = True,
        eps: float = 1e-9) -> dict:
    """把上面那段公式逐行跑一遍，返回 F/M/S/D/DEV/W/SUM/MEAN 全序列。"""
    k1, k2, k3 = int(round(p * N)), int(round(2 * p * N)), int(round(4 * p * N))
    if min(k1, k2, k3) < 1:
        raise ValueError(f"周期 {k1}/{k2}/{k3} 出现 0")

    F, M, S = ma(close, k1), ma(close, k2), ma(close, k3)
    n = len(close)

    # 方向只看 F−S 与 M−S 的符号，判等留 eps 容差（与主实现同一条判据）。
    # 逐根判定、就地沿用，不绕 VALUEWHEN——三线没值的根不能把上一根的值冲掉
    D: List[int] = []
    last = 0
    for i in range(n):
        f, m, s = F[i], M[i], S[i]
        if f is not None and m is not None and s is not None:
            b = cmp_(f, s, eps)
            c = cmp_(m, s, eps)
            if b > 0 and c > 0:
                last = 1
            elif b < 0 and c < 0:
                last = -1
        D.append(last)

    DEV: List[Optional[float]] = []
    for i in range(n):
        d, f, m, s = D[i], F[i], M[i], S[i]
        if d == 0 or f is None or m is None or s is None:
            DEV.append(None)
        elif d > 0:
            DEV.append(max(f, m) - s)
        else:
            DEV.append(min(f, m) - s)

    prev = ref(D, 1)                    # 注意别用局部名 ref，会遮住同名函数
    flip = [True] + [D[i] != prev[i] for i in range(1, n)]
    W = [v + 1 if plus_one else v for v in barslast(flip)]

    SUM: List[Optional[float]] = []
    MEAN: List[Optional[float]] = []
    for i in range(n):
        if D[i] == 0 or W[i] <= 0:
            SUM.append(None)
            MEAN.append(None)
            continue
        s = sum_n(DEV[: i + 1], W[i])
        SUM.append(s)
        MEAN.append(None if s is None else s / W[i])

    return dict(F=F, M=M, S=S, D=D, DEV=DEV, W=W, SUM_DEV=SUM, MEAN_DEV=MEAN)


def sign(x) -> int:
    """符号：None / NaN → 0。"""
    if x is None or x != x:
        return 0
    return 1 if x > 0 else (-1 if x < 0 else 0)


__all__ = [
    "ma", "ref", "if_", "valuewhen", "barslast", "sum_n", "cmp_", "run", "sign",
]
