"""契约层 · 核心对象：市场 / 品种 / 方向 / 层级 / 标的 / 行情帧。

**稳定性：FROZEN（契约版本 1）**。只允许“带默认值的向后兼容新增”；
改字段语义、改类型、改必填性，都必须升 ``CONTRACT_VERSION`` 并写迁移说明。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any, Dict, Tuple

import numpy as np
import pandas as pd

from .errors import ContractError
from .interop import to_jsonable

# 行情帧必备列；其余列（volume/amount/turnover…）允许存在，不得依赖其一定存在。
BAR_COLUMNS: Tuple[str, ...] = ("open", "high", "low", "close")
OPTIONAL_BAR_COLUMNS: Tuple[str, ...] = ("volume", "amount")


class Market(str, Enum):
    """市场。用于代码解析、交易制度假设与数据源路由。"""

    CN = "cn"
    HK = "hk"
    US = "us"
    GLOBAL = "global"

    @property
    def text(self) -> str:
        return {"cn": "A股", "hk": "港股", "us": "美股", "global": "全球"}[self.value]


class InstrumentKind(str, Enum):
    """品种。个股/指数/ETF 共用一套标的抽象，区别在品种与供应方。"""

    STOCK = "stock"
    ETF = "etf"
    INDEX = "index"
    FUND = "fund"
    BOND = "bond"
    FUTURES = "futures"
    OTHER = "other"

    @property
    def text(self) -> str:
        return {
            "stock": "个股",
            "etf": "场内基金",
            "index": "指数",
            "fund": "场外基金",
            "bond": "可转债",
            "futures": "期货",
            "other": "其他",
        }[self.value]


class Direction(IntEnum):
    """方向：向下 −1 / 无方向 0 / 向上 +1。

    与分离散口径一致：**0 只表示“尚未出现任何方向事件”**，不表示“走平”。
    """

    DOWN = -1
    NONE = 0
    UP = 1

    @property
    def text(self) -> str:
        return direction_text(int(self))


def direction_text(d: int) -> str:
    """方向整数 → 中文。陌生值一律报“无方向”，不抛异常（报告层不能因一个坏值崩）。"""
    return {1: "向上", -1: "向下"}.get(int(d), "无方向")


class Level(str, Enum):
    """分型 / 笔 / 段 / 势。四个层级各自独立判方向，不互为前提。"""

    FENXING = "分型"
    BI = "笔"
    DUAN = "段"
    SHI = "势"


#: 由小到大的固定层级顺序（报告与力度比较都按这个顺序，不按字典序）
LEVELS: Tuple[str, ...] = ("分型", "笔", "段", "势")


class GroupSet(str, Enum):
    """同周期三组均线组；决定四个层级各自的基准周期 p。"""

    FIRST = "第1组"
    SECOND = "第2组"
    THIRD = "第3组"


@dataclass(frozen=True)
class Instrument:
    """标的。个股/指数/ETF 共用；供应方按 ``market``/``kind`` 决定路由。"""

    symbol: str
    market: Market = Market.CN
    kind: InstrumentKind = InstrumentKind.STOCK
    name: str = ""
    currency: str = "CNY"

    def __post_init__(self) -> None:
        if not str(self.symbol).strip():
            raise ContractError("Instrument.symbol 不能为空")
        object.__setattr__(self, "symbol", str(self.symbol).strip())
        if not isinstance(self.market, Market):
            object.__setattr__(self, "market", Market(str(self.market)))
        if not isinstance(self.kind, InstrumentKind):
            object.__setattr__(self, "kind", InstrumentKind(str(self.kind)))
        if not self.name:
            object.__setattr__(self, "name", str(self.symbol))

    @property
    def key(self) -> str:
        """稳定主键：``market:symbol``，跨数据源/跨技能通用。"""
        return f"{self.market.value}:{self.symbol}"

    @property
    def display(self) -> str:
        return f"{self.name}({self.symbol})" if self.name != self.symbol else self.symbol

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass
class BarFrame:
    """一段行情。**Point-in-Time**：``as_of`` 之后的数据不允许出现在 ``frame`` 里。

    数据层负责清洗与复权；契约层只校验，不静默修补——脏数据要在数据层显式降级并记录。
    """

    instrument: Instrument
    frame: pd.DataFrame
    source: str = ""
    adjust: str = "qfq"
    as_of: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        df = self.frame
        if not isinstance(df, pd.DataFrame):
            raise ContractError(f"BarFrame.frame 必须是 DataFrame，收到 {type(df).__name__}")
        missing = [c for c in BAR_COLUMNS if c not in df.columns]
        if missing:
            raise ContractError(f"{self.instrument.key} 行情缺列：{missing}（需要 {list(BAR_COLUMNS)}）")
        if not isinstance(df.index, pd.DatetimeIndex):
            try:
                df = df.copy()
                df.index = pd.to_datetime(df.index)
            except Exception as exc:  # noqa: BLE001 - 统一转为契约错误
                raise ContractError(f"{self.instrument.key} 行情索引不是日期：{exc}") from exc
        if df.index.tz is not None:
            df = df.copy()
            df.index = df.index.tz_localize(None)

        df = df.copy()
        for col in BAR_COLUMNS:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
        close = df["close"].to_numpy(dtype=float)
        bad = int(np.sum(~np.isfinite(close)))
        if bad:
            raise ContractError(
                f"{self.instrument.key} 行情含 {bad} 根非有限收盘价；应在数据层清洗后再交给契约层"
            )
        df = df[~df.index.duplicated(keep="last")].sort_index()

        if self.as_of and len(df):
            last = pd.Timestamp(df.index[-1]).normalize()
            cutoff = pd.Timestamp(self.as_of).normalize()
            if last > cutoff:
                raise ContractError(
                    f"{self.instrument.key} 行情末日 {last.date()} 晚于 PIT 截止 {cutoff.date()}；"
                    "数据层必须按 as_of 截断"
                )
        self.frame = df

    def __len__(self) -> int:
        return int(len(self.frame))

    @property
    def close(self) -> np.ndarray:
        return self.frame["close"].to_numpy(dtype=float)

    @property
    def first_date(self) -> str:
        if len(self.frame) == 0:
            return ""
        return pd.Timestamp(self.frame.index[0]).strftime("%Y-%m-%d")

    @property
    def last_date(self) -> str:
        if len(self.frame) == 0:
            return ""
        return pd.Timestamp(self.frame.index[-1]).strftime("%Y-%m-%d")

    def summary(self) -> Dict[str, Any]:
        """给运行清单/报告用的摘要（不含全量数据）。"""
        return {
            "instrument": self.instrument.as_dict(),
            "bars": len(self),
            "first_date": self.first_date,
            "last_date": self.last_date,
            "source": self.source,
            "adjust": self.adjust,
            "as_of": self.as_of,
            "columns": list(self.frame.columns),
        }

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self.summary())


__all__ = [
    "BAR_COLUMNS",
    "OPTIONAL_BAR_COLUMNS",
    "Market",
    "InstrumentKind",
    "Direction",
    "direction_text",
    "Level",
    "LEVELS",
    "GroupSet",
    "Instrument",
    "BarFrame",
]
