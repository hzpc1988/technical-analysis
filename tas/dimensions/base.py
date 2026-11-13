"""维度插件基类与上下文。

**扩展点**：新增一个分析维度（基本面 / 基金指数 / 资金面 …）只需三步：

1. 建一个类继承 :class:`AnalysisDimension`，声明 ``dimension_id``、``required_capabilities``，
   实现 :meth:`analyze` 返回 :class:`DimensionResult`；
2. 在 ``dimensions/builtin.py`` 里注册（本仓库内维度），或在自己的包里用 entry point
   ``tas.dimensions = "your_pkg:register"``（第三方维度，本技能核心不用改一行）；
3. 选股规格里把该维度 ``enabled`` 置 true 并给权重即可参与选股。

维度之间**不互相调用**：各自只产出自己的 ``DimensionResult``（score/factors/readings/signals），
组合在评分层完成。这样基本面维度上线时，技术面维度的代码与测试完全不受影响。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..contracts import (
    BarFrame,
    Capability,
    CapabilityNotAvailable,
    DimensionResult,
    DimensionStatus,
    Instrument,
    ProviderHubProtocol,
    direction_text,
)
from ..contracts.core import LEVELS


@dataclass
class DimensionContext:
    """维度分析的输入上下文。数据按需取：维度声明能力，上下文负责取数与缓存。"""

    instrument: Instrument
    hub: ProviderHubProtocol
    as_of: str = ""
    start: str = "2018-01-01"
    end: Optional[str] = None
    adjust: str = "qfq"
    config: Dict[str, Any] = field(default_factory=dict)
    bars: Optional[BarFrame] = None
    shared: Dict[str, Any] = field(default_factory=dict)  # 同一次运行内跨维度共享只读缓存

    @property
    def effective_end(self) -> str:
        return self.end or self.as_of or ""

    def require_bars(self) -> BarFrame:
        """行情是技术面的唯一硬需求；取不到就抛 ``DataError``（不吞、不造空数据）。"""
        if self.bars is None:
            self.bars = self.hub.get_bars(
                self.instrument,
                start=self.start,
                end=self.effective_end or None,
                adjust=self.adjust,
            )
        return self.bars


class AnalysisDimension(ABC):
    """分析维度插件协议。

    子类必须设置：

    - ``dimension_id``：稳定小写 id（写进选股规格与 JSON 契约，**改名即破坏兼容**）
    - ``display_name``：报告显示名
    - ``version``：维度口径版本；口径变化必须升版本并写进运行清单
    - ``required_capabilities``：需要的数据能力；``ProviderHub`` 缺能力时维度自动降级为
      ``unsupported``，不会让整次运行失败
    - ``status``：``available`` / ``planned`` / ``deprecated``
    """

    dimension_id: str = ""
    display_name: str = ""
    version: str = "0.1.0"
    status: str = "available"
    description: str = ""
    required_capabilities: Tuple[Capability, ...] = ()
    report_sections: Tuple[str, ...] = ()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls.__name__ not in {"PlannedDimension"} and not cls.dimension_id:
            raise TypeError(f"{cls.__name__} 必须声明 dimension_id")

    # -- 元信息 -------------------------------------------------------------
    def manifest(self) -> Dict[str, Any]:
        return {
            "dimension_id": self.dimension_id,
            "display_name": self.display_name,
            "version": self.version,
            "status": self.status,
            "description": self.description,
            "required_capabilities": [c.value for c in self.required_capabilities],
            "report_sections": list(self.report_sections),
        }

    def report_section_ids(self) -> Tuple[str, ...]:
        return tuple(self.report_sections)

    # -- 能力协商 -----------------------------------------------------------
    def missing_capabilities(self, hub: ProviderHubProtocol) -> List[str]:
        return [c.value for c in self.required_capabilities if not _hub_available(hub, c)]

    def capabilities_ok(self, hub: ProviderHubProtocol) -> bool:
        return not self.missing_capabilities(hub)

    def unsupported_result(self, as_of: str = "", reason: str = "") -> DimensionResult:
        reasons = [reason] if reason else []
        missing = self.missing_capabilities(_NullHub())  # 只在无 hub 时使用
        if missing:
            reasons.append("缺少数据能力：" + "、".join(missing))
        return DimensionResult(
            dimension=self.dimension_id,
            version=self.version,
            status=DimensionStatus.UNSUPPORTED,
            as_of=as_of,
            degraded=reasons,
            meta=self.manifest(),
        )

    # -- 分析 ---------------------------------------------------------------
    @abstractmethod
    def analyze(self, ctx: DimensionContext) -> DimensionResult:
        """返回该维度对单标的的完整结果。实现必须自己处理降级并显式记录。"""

    # -- 扩展钩子 -----------------------------------------------------------
    def factors(self) -> Sequence[Any]:
        """该维度自带的可注册因子（默认无；评分也可直接用 ``DimensionResult.factors``）。"""
        return ()


class PlannedDimension(AnalysisDimension):
    """预留维度：接口已冻结、实现未接入。返回 ``unsupported``，绝不产出假数据。"""

    status = "planned"
    roadmap: str = ""

    def analyze(self, ctx: DimensionContext) -> DimensionResult:
        return DimensionResult(
            dimension=self.dimension_id,
            version=self.version,
            status=DimensionStatus.UNSUPPORTED,
            as_of=ctx.as_of,
            evidence=[f"「{self.display_name}」维度尚未实现。{self.roadmap}".strip()],
            degraded=["planned：等待数据能力与口径接入；不参与评分"],
            meta={
                **self.manifest(),
                "required_capabilities": [c.value for c in self.required_capabilities],
                "missing_capabilities": self.missing_capabilities(ctx.hub),
            },
        )


class _NullHub:
    """只在 ``unsupported_result`` 无 hub 推导缺失能力时用；一律返回不可用。"""

    def available(self, capability: Capability) -> bool:  # noqa: ARG002
        return False


def _hub_available(hub: Any, capability: Capability) -> bool:
    try:
        return bool(hub.available(capability))
    except Exception:  # noqa: BLE001 - 能力查询失败按不可用处理，交给降级链路
        return False


# ---------------------------------------------------------------------------
# 结果构造与评分小工具（维度实现共用，避免各写一套）
# ---------------------------------------------------------------------------
def make_result(
    dimension: str,
    version: str,
    *,
    as_of: str = "",
    status: DimensionStatus = DimensionStatus.OK,
    score: Optional[float] = None,
    factors: Optional[Dict[str, float]] = None,
    readings: Optional[Dict[str, Any]] = None,
    signals: Optional[List[Any]] = None,
    evidence: Optional[List[str]] = None,
    degraded: Optional[List[str]] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> DimensionResult:
    return DimensionResult(
        dimension=dimension,
        version=version,
        status=status,
        as_of=as_of,
        score=score,
        factors=dict(factors or {}),
        readings=dict(readings or {}),
        signals=list(signals or []),
        evidence=list(evidence or []),
        degraded=list(degraded or []),
        meta=dict(meta or {}),
    )


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def weighted_score(components: Dict[str, Optional[float]], weights: Dict[str, float]) -> Optional[float]:
    """分项分（0–100）× 权重 → 综合分；缺失分项按权重重新归一，全缺失返回 None。"""
    total_w = 0.0
    acc = 0.0
    for name, weight in weights.items():
        value = components.get(name)
        if weight <= 0 or value is None:
            continue
        acc += float(weight) * clamp(float(value))
        total_w += float(weight)
    if total_w <= 0:
        return None
    return clamp(acc / total_w)


def direction_summary(dirs: Dict[str, int]) -> str:
    """给报告用的一句话方向摘要，如「势向上 · 段向上 · 笔向上 · 分型向下」。"""
    parts = []
    for level in LEVELS:
        if level in dirs:
            parts.append(f"{level}{direction_text(dirs[level])}")
    return " · ".join(parts)


__all__ = [
    "DimensionContext",
    "AnalysisDimension",
    "PlannedDimension",
    "make_result",
    "clamp",
    "weighted_score",
    "direction_summary",
]
