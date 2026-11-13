"""契约层 · 能力与供应方协议（为基本面 / 基金指数 / 资金面预留的正式接口）。

**这是本技能最重要的预留面。** 技术面只需要 ``BARS``；以后接基本面、资金面、基金档案时，
新数据方实现对应 ``Protocol`` 并注册到 ``ProviderHub``，新维度声明自己需要哪些
``Capability``，核心代码一行不改。

约定：

- 一个供应方只声明**一个**能力（一个 API 一个协议），天然可组合；
- ``priority`` 数字越小越优先；同能力多供应方按优先级回退，失败逐级降级并记录；
- 所有快照都是 **PIT（Point-in-Time）**：``as_of`` 之后的信息不得出现在快照里；
- 未来能力的快照字段允许扩展，但 ``instrument / as_of / source`` 为必填；
- 能力不可用时抛 ``CapabilityNotAvailable``，**不许返回空 DataFrame 假装有数据**。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Protocol, Sequence, runtime_checkable

from .core import BarFrame, Instrument


class Capability(str, Enum):
    """数据能力。技术面 v1 只用 BARS；其余为已声明、未接入的预留能力。"""

    BARS = "bars"                      # 行情：开高低收量额（已接入：腾讯 / 本地 / 合成）
    FUNDAMENTALS = "fundamentals"      # 基本面：财报与派生指标（预留）
    CAPITAL_FLOWS = "capital_flows"    # 资金面：北向、融资融券、主力/大单（预留）
    FUND_PROFILE = "fund_profile"      # 基金档案：类型、经理、跟踪指数、费率（预留）
    INDEX_MEMBERS = "index_members"    # 指数成分与权重（预留，选股池来源）
    MACRO = "macro"                    # 宏观：利率、通胀、货币供应（预留）
    CONSENSUS = "consensus"           # 一致预期：盈利预测、评级（预留）
    NEWS = "news"                     # 新闻/公告（预留，先占位不实现）

    @property
    def text(self) -> str:
        return {
            "bars": "行情",
            "fundamentals": "基本面",
            "capital_flows": "资金面",
            "fund_profile": "基金档案",
            "index_members": "指数成分",
            "macro": "宏观",
            "consensus": "一致预期",
            "news": "新闻公告",
        }[self.value]


# ---------------------------------------------------------------------------
# 未来能力的快照契约（预留；v1 不实现供应方，但对象先冻结好，避免以后各写各的）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FundamentalSnapshot:
    """基本面快照（预留契约）。字段名与口径在接入时由「基本面口径文档」扩充。"""

    instrument: Instrument
    as_of: str
    report_date: str                      # 财报可见日（PIT 用 reportDate，不是报告期）
    fields: Dict[str, float] = field(default_factory=dict)
    source: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CapitalFlowSnapshot:
    """资金面快照（预留契约）。``windows`` 放窗口聚合值，如 ``{"north_5d": 1.2e8}``。"""

    instrument: Instrument
    as_of: str
    windows: Dict[str, float] = field(default_factory=dict)
    source: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FundProfile:
    """基金/ETF 档案（预留契约）。"""

    instrument: Instrument
    as_of: str
    fund_type: str = ""
    manager: str = ""
    inception: str = ""
    aum: Optional[float] = None
    tracking_index: str = ""
    fees: Dict[str, float] = field(default_factory=dict)
    source: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IndexMembership:
    """指数成分与权重（预留契约）。选股池/选基池的正式来源。"""

    index: Instrument
    as_of: str
    members: Sequence[Instrument] = ()
    weights: Dict[str, float] = field(default_factory=dict)
    source: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 供应方协议（Protocol：第三方无需继承我们的基类，结构匹配即可）
# ---------------------------------------------------------------------------
@runtime_checkable
class Provider(Protocol):
    """所有供应方的共同面。"""

    provider_id: str
    capability: Capability
    priority: int

    def supports(self, instrument: Instrument) -> bool: ...

    def describe(self) -> Dict[str, Any]: ...


@runtime_checkable
class BarProvider(Provider, Protocol):
    def fetch_bars(
        self,
        instrument: Instrument,
        start: str,
        end: str,
        adjust: str = "qfq",
    ) -> BarFrame: ...


@runtime_checkable
class FundamentalProvider(Provider, Protocol):
    def fetch_fundamentals(self, instrument: Instrument, as_of: str) -> FundamentalSnapshot: ...


@runtime_checkable
class CapitalFlowProvider(Provider, Protocol):
    def fetch_capital_flows(self, instrument: Instrument, as_of: str) -> CapitalFlowSnapshot: ...


@runtime_checkable
class FundProfileProvider(Provider, Protocol):
    def fetch_fund_profile(self, instrument: Instrument, as_of: str) -> FundProfile: ...


@runtime_checkable
class IndexMembersProvider(Provider, Protocol):
    def fetch_index_members(self, index: Instrument, as_of: str) -> IndexMembership: ...


@runtime_checkable
class ProviderHubProtocol(Protocol):
    """维度层只依赖这个协议，不依赖具体数据实现（便于单测注入假供应方）。"""

    def available(self, capability: Capability) -> bool: ...

    def describe(self) -> Dict[str, List[Dict[str, Any]]]: ...

    def get_bars(
        self,
        instrument: Instrument,
        start: str = "2018-01-01",
        end: Optional[str] = None,
        adjust: str = "qfq",
    ) -> BarFrame: ...

    def get(self, capability: Capability, instrument: Instrument, **kwargs: Any) -> Any:
        """预留：按能力取快照（未来基本面/资金面/基金档案统一走这里）。"""
        ...


__all__ = [
    "Capability",
    "FundamentalSnapshot",
    "CapitalFlowSnapshot",
    "FundProfile",
    "IndexMembership",
    "Provider",
    "BarProvider",
    "FundamentalProvider",
    "CapitalFlowProvider",
    "FundProfileProvider",
    "IndexMembersProvider",
    "ProviderHubProtocol",
]
