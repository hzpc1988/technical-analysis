"""K 线合成：把 n 根小周期合成一根大周期。

通达信里「4 分钟」= 4 根 1 分钟，「4 小时」= 4 根 60 分钟（A 股一天正好 4 小时），
「4 天」= 4 根日线。都按「每 n 根一根」处理，不按自然时间对齐——
所以跨交易日、跨午休的边界跟着根数走，与参考实现一致。

口径与 v10 基线 `tdx_quant/resample.py` 逐行一致。
"""
from __future__ import annotations

import pandas as pd


def to_bars(df: pd.DataFrame, n: int) -> pd.DataFrame:
    """每 n 根合成一根。时间取组内第一根，价格取首开/最高/最低/末收，量额求和。

    - `n < 1` 抛 ValueError；
    - 末尾不足一组的根直接丢弃（与基线一致，不补不缩）；
    - 保留 `df.attrs`，并写入 `attrs["resample"]`。
    """
    if n < 1:
        raise ValueError(f"合成根数必须 >= 1，收到 {n}")
    if n == 1:
        return df.copy()

    k = df.shape[0] // n
    if k == 0:
        return df.iloc[0:0].copy()

    body = df.iloc[: k * n]
    out = pd.DataFrame(index=body.index[::n])

    out["open"] = body["open"].to_numpy().reshape(k, n)[:, 0]
    out["high"] = body["high"].to_numpy().reshape(k, n).max(axis=1)
    out["low"] = body["low"].to_numpy().reshape(k, n).min(axis=1)
    out["close"] = body["close"].to_numpy().reshape(k, n)[:, -1]
    if "volume" in body:
        out["volume"] = body["volume"].to_numpy().reshape(k, n).sum(axis=1)
    if "amount" in body:
        out["amount"] = body["amount"].to_numpy().reshape(k, n).sum(axis=1)
    out.attrs.update(df.attrs)
    out.attrs["resample"] = f"{n} 根合 1"
    return out


__all__ = ["to_bars"]
