"""数据层 · OHLC 清洗（移植基线 ``tdx_quant.datafeed._clean`` 的已验证口径）。

清洗规则（与 ``tas/data/API.md`` 逐条对应）：

1. 索引转 ``DatetimeIndex``、去时区、排序、去重（保留最后一条）；
2. OHLC 数值化；任意 OHLC 非有限或 ``<= 0`` 的根丢弃（指数偶发 0 值行）；
3. ``high < max(open, close)`` / ``low > min(open, close)`` / ``high < low`` 的矛盾根丢弃；
4. 前复权把**开头连续一段**价格压成负数时，只砍开头连续段（复权因子溢出）；
   中途负价视为真实脏数据整行丢弃并记入 ``CleanReport.notes``；
5. 清洗后仍不足 30 根抛 :class:`DataError`；
6. 返回的 DataFrame 只保留 OHLC（有则加 volume/amount），``attrs["clean_report"]`` 记录统计。

清洗只做“丢脏数据”，不做复权计算：复权由供应方在取数时指定口径。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple

import numpy as np
import pandas as pd

from ..contracts import BAR_COLUMNS, DataError

__all__ = ["CleanReport", "clean_ohlc", "MIN_BARS", "COLUMN_ALIASES"]

#: 清洗后最少根数：均线组最慢一条要 4pN 根才有值，低于 30 根无法给出任何稳定读数。
MIN_BARS = 30

#: 中英文列名别名（兼容本地 CSV / 基线导出 / 数据源原始列）。
COLUMN_ALIASES = {
    "date": "date",
    "日期": "date",
    "时间": "date",
    "trade_date": "date",
    "time": "date",
    "open": "open",
    "开盘": "open",
    "开盘价": "open",
    "high": "high",
    "最高": "high",
    "最高价": "high",
    "low": "low",
    "最低": "low",
    "最低价": "low",
    "close": "close",
    "收盘": "close",
    "收盘价": "close",
    "volume": "volume",
    "vol": "volume",
    "成交量": "volume",
    "amount": "amount",
    "成交额": "amount",
    "成交金额": "amount",
}

_PRICE_COLUMNS: Tuple[str, ...] = tuple(BAR_COLUMNS)


@dataclass
class CleanReport:
    """清洗统计（写进缓存 meta 与 ``DataFrame.attrs``，报告层可如实展示降级原因）。"""

    dropped_zero: int = 0
    dropped_ohlc_bad: int = 0
    dropped_leading_negative: int = 0
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "dropped_zero": int(self.dropped_zero),
            "dropped_ohlc_bad": int(self.dropped_ohlc_bad),
            "dropped_leading_negative": int(self.dropped_leading_negative),
            "notes": list(self.notes),
        }

    @property
    def dropped_total(self) -> int:
        return int(self.dropped_zero + self.dropped_ohlc_bad + self.dropped_leading_negative)


def _to_datetime_index(df: pd.DataFrame) -> pd.DataFrame:
    """统一索引：日期列 → DatetimeIndex；去时区；排序；去重（保留最后一条）。"""
    d = df.copy()
    d.columns = [
        COLUMN_ALIASES.get(str(c).strip().lower(), str(c).strip().lower())
        for c in d.columns
    ]
    d = d.loc[:, ~d.columns.duplicated()]

    if "date" in d.columns:
        d["date"] = pd.to_datetime(d["date"], errors="coerce")
        d = d.set_index("date")
    else:
        try:
            d.index = pd.to_datetime(d.index)
        except Exception as exc:  # noqa: BLE001 - 统一转数据层错误
            raise DataError(f"行情索引无法解析为日期：{exc}") from exc

    if not isinstance(d.index, pd.DatetimeIndex):
        raise DataError("行情索引转换后不是 DatetimeIndex，无法计算技术面")
    if d.index.tz is not None:
        d.index = d.index.tz_localize(None)
    d = d[~d.index.isna()]
    d = d.sort_index(kind="stable")
    d = d[~d.index.duplicated(keep="last")]
    d.index.name = "date"
    return d


def _numeric(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    for col in _PRICE_COLUMNS:
        if col not in d.columns:
            missing = [c for c in _PRICE_COLUMNS if c not in d.columns]
            raise DataError(
                f"行情缺少必要列：{missing}（需要 {list(_PRICE_COLUMNS)}）；"
                "本地 CSV 请用 date,open,high,low,close 列名"
            )
        d[col] = pd.to_numeric(d[col], errors="coerce").astype(float)
    for col in ("volume", "amount"):
        if col in d.columns:
            d[col] = pd.to_numeric(d[col], errors="coerce").astype(float)
    return d


def clean_ohlc(df: pd.DataFrame, adjust: str = "qfq") -> Tuple[pd.DataFrame, CleanReport]:
    """清洗一段行情，返回 ``(干净 DataFrame, CleanReport)``。

    ``adjust`` 只用于统计与提示（例如前复权负价说明），不影响清洗逻辑。
    输入 DataFrame 允许带 ``date`` 列或日期索引；输出索引为 ``DatetimeIndex``（无时区）。
    """
    if not isinstance(df, pd.DataFrame):
        raise DataError(f"clean_ohlc 需要 DataFrame，收到 {type(df).__name__}")
    if df.empty:
        raise DataError(f"行情为空（0 根），无法清洗与计算技术面（adjust={adjust}）")

    report = CleanReport()
    d = _to_datetime_index(df)
    d = _numeric(d)

    prices = d[list(_PRICE_COLUMNS)]

    # 4) 前复权开头连续负价段：只砍开头，不动中途（中途是真实脏数据）。
    negative = (prices < 0).any(axis=1).to_numpy()
    lead = 0
    while lead < negative.size and negative[lead]:
        lead += 1
    if lead:
        d = d.iloc[lead:]
        prices = d[list(_PRICE_COLUMNS)]
        report.dropped_leading_negative = lead
        report.notes.append(
            f"前复权开头 {lead} 根价格为负（复权因子溢出），已整段剔除；"
            "如需更长历史建议改用不复权（adjust=none）或后复权（adjust=hfq）"
        )

    # 2) 任意 OHLC 非有限或 <= 0 的根丢弃（含指数偶发 0 值行）。
    values = prices.to_numpy(dtype=float)
    finite = np.isfinite(values)
    bad_zero = (~finite.all(axis=1)) | (values <= 0).any(axis=1)
    n_zero = int(bad_zero.sum())
    if n_zero:
        mid_negative = int(((values < 0) & finite).any(axis=1).sum())
        d = d[~bad_zero]
        report.dropped_zero = n_zero
        report.notes.append(f"丢弃 {n_zero} 根非正/非有限价格行（含指数偶发 0 值行）")
        if mid_negative:
            report.notes.append(
                f"中途出现 {mid_negative} 根负价（非开头连续段，按真实脏数据整行丢弃）"
            )

    # 3) OHLC 自相矛盾的行丢弃。
    o = d["open"].to_numpy(dtype=float)
    h = d["high"].to_numpy(dtype=float)
    lo = d["low"].to_numpy(dtype=float)
    c = d["close"].to_numpy(dtype=float)
    bad_ohlc = (h < np.maximum(o, c)) | (lo > np.minimum(o, c)) | (h < lo)
    n_bad_ohlc = int(bad_ohlc.sum())
    if n_bad_ohlc:
        d = d[~bad_ohlc]
        report.dropped_ohlc_bad = n_bad_ohlc
        report.notes.append(f"丢弃 {n_bad_ohlc} 根 OHLC 自相矛盾的行（high/low 与开收盘不符）")

    # 5) 行数不足。
    if len(d) < MIN_BARS:
        raise DataError(
            f"清洗后仅剩 {len(d)} 根 K 线，不足 {MIN_BARS} 根，无法计算技术面指标"
            f"（原始 {len(df)} 根，adjust={adjust}）；请检查数据源、放宽起始日期或改用不复权"
        )

    # 6) 只保留 OHLC(+volume/amount)，统计写进 attrs。
    keep = [c for c in (*_PRICE_COLUMNS, "volume", "amount") if c in d.columns]
    out = d[keep].copy()
    out.attrs["adjust"] = adjust
    out.attrs["clean_report"] = report.as_dict()
    out.attrs["clean_note"] = "；".join(report.notes)
    return out, report
