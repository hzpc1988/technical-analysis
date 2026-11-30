"""Baostock 供应方（可选）：A 股日线，免费、长历史。

本模块只做两件事：
- ``baostock_code()``：``sh600519`` → ``sh.600519``；
- ``BaoStockBarProvider``：实现 BARS 协议，逐只查询（Baostock 单连接，不适合高并发）。

Baostock 未安装时导入本模块不报错；实例化/调用时才给出中文错误。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import pandas as pd

from ..contracts import BAR_COLUMNS, BarFrame, Capability, DataError, Instrument, Market


def baostock_code(symbol: str) -> str:
    s = str(symbol).strip().lower()
    if s.startswith(("sh.", "sz.", "bj.")):
        return s
    if s.startswith(("sh", "sz", "bj")) and len(s) == 8:
        return f"{s[:2]}.{s[2:]}"
    raise DataError(f"Baostock 需要 sh/sz/bj 前缀代码，收到 {symbol!r}")


class BaoStockBarProvider:
    provider_id = "baostock"
    capability = Capability.BARS
    priority = 5

    def supports(self, instrument: Instrument) -> bool:
        try:
            return instrument.market is Market.CN and bool(baostock_code(instrument.symbol))
        except (DataError, TypeError, AttributeError):
            return False

    def describe(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "capability": self.capability.value,
            "priority": self.priority,
            "display_name": "Baostock（免费，长历史；逐只查询）",
            "markets": ["cn"],
            "kinds": ["stock", "etf", "index"],
            "adjust": ["qfq", "hfq", "none"],
            "note": "需 pip install baostock；单连接串行，不适合全A高并发；全A建议分片多进程预取",
        }

    def fetch_bars(
        self,
        instrument: Instrument,
        start: str = "2018-01-01",
        end: Optional[str] = None,
        adjust: str = "qfq",
        as_of: Optional[str] = None,
    ) -> BarFrame:
        try:
            import baostock as bs
        except ImportError as exc:
            raise DataError("Baostock 未安装：请先 pip install baostock") from exc
        if not self.supports(instrument):
            raise DataError(f"Baostock 不支持标的 {instrument.display}")
        code = baostock_code(instrument.symbol)
        adjustflag = {"qfq": "2", "hfq": "1", "none": "3"}.get(adjust)
        if adjustflag is None:
            raise DataError(f"Baostock 不支持复权口径：{adjust!r}")
        end_s = end or as_of or "2026-11-27"
        login = bs.login()
        if login.error_code != "0":
            raise DataError(f"Baostock 登录失败：{login.error_msg}")
        try:
            rs = bs.query_history_k_data_plus(
                code, "date,open,high,low,close,volume",
                start_date=start, end_date=end_s, frequency="d", adjustflag=adjustflag,
            )
            rows = []
            while rs.error_code == "0" and rs.next():
                rows.append(rs.get_row_data())
        finally:
            bs.logout()
        if not rows:
            raise DataError(f"Baostock 返回空数据：{instrument.display}")
        frame = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
        frame["date"] = pd.to_datetime(frame["date"])
        for col in ("open", "high", "low", "close", "volume"):
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
        frame = frame.set_index("date").sort_index()
        frame = frame.dropna(subset=["close"])
        if frame.empty:
            raise DataError(f"Baostock 清洗后为空：{instrument.display}")
        return BarFrame(
            instrument=instrument, frame=frame[list(BAR_COLUMNS) + ["volume"]],
            source=self.provider_id, adjust=adjust, as_of=as_of or end_s,
            meta={"provider": self.provider_id, "code": code},
        )
