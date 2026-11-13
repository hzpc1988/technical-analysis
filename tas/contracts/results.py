"""契约层 · 分析结果与运行清单。

对象分四组，全部可 JSON 化（``as_dict()``）：

一、单标的读数
    ``LevelReading``      某一层级（分型/笔/段/势）当根读数
    ``SegmentPower``      一个 8 类段（同标签连续区间）的力度统计
    ``StrengthReading``   某一层级的力度读数（当前段 vs 前同向段/前反向段）
    ``StrengthProfile``   四层力度汇总（共振、综合）

二、维度结果
    ``Signal`` / ``DimensionResult``

三、选股结果
    ``Candidate`` / ``ScreenResult``

四、运行清单
    ``RunManifest``       数据源、版本、指纹、降级项——报告可复现的依据
"""
from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..version import CONTRACT_VERSION
from .capabilities import Capability
from .core import Direction, Instrument, direction_text
from .interop import to_jsonable


class DimensionStatus(str, Enum):
    """维度结果状态。**降级必须显式**，不允许用空数据冒充正常。"""

    OK = "ok"                    # 正常
    DEGRADED = "degraded"        # 有结果但有降级（样本不足、字段缺失、数据陈旧…）
    UNSUPPORTED = "unsupported"  # 该维度未实现/不可用（planned 维度）
    ERROR = "error"              # 分析过程异常（带原因，不吞）

    @property
    def text(self) -> str:
        return {
            "ok": "正常",
            "degraded": "降级",
            "unsupported": "未实现",
            "error": "错误",
        }[self.value]


# ---------------------------------------------------------------------------
# 一、单标的读数
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LevelReading:
    """某一层级在最后一根上的读数。字段与定义文档 §一~§三 一一对应。"""

    level: str                      # 分型 / 笔 / 段 / 势
    p: int                          # 该层级的基准周期 p（快线 F 的周期为 p·N）
    f: float
    m: float
    s: float
    b: int                          # F−S 的符号，方向只由 b、c 定
    c: int                          # M−S 的符号
    a: int                          # F−M 的符号，只描述快线相对中线
    direction: int                  # +1 / 0 / −1
    perm: str                       # F>M>S 等 6 种排列；相等时为 “—”
    state: str                      # 如 “F>M>S·向上”“—·缺线”
    dev: float
    sum_dev: float
    mean_dev: float
    window: int                     # 本段根数 W（含翻转当根）
    momentum: str                   # 增强 / 衰减 / 持平 / —
    bars_since_flip: int
    flips: int                      # 历史翻转次数（该层级）
    valid: bool                     # b、c 均非零且方向已定

    @property
    def dir_text(self) -> str:
        return direction_text(self.direction)

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class SegmentPower:
    """一个 8 类段的力度统计。段 = 标签（排列+方向）连续的区间。

    ``power`` 与 ``mean_dev_rel`` 是**无量纲**的力度读数，供跨标的比较：
    ``mean_dev_rel = |MEAN_DEV| / |S(段末)|``，即离差占慢线价格的比例。
    """

    level: str
    direction: int
    start_pos: int
    end_pos: int
    start_date: str
    end_date: str
    bars: int
    label: str                      # 8 类标签，如 “F>M>S·向上”
    change_pct: float               # 段内涨跌幅（%）
    dev_last: float                 # 段末一根的 DEV
    sum_dev: float
    mean_dev: float
    mean_dev_rel: float             # |MEAN_DEV| / |S_end|；S 无效时为 NaN→null
    is_current: bool = False        # 是否当前仍在走的段

    @property
    def power(self) -> float:
        return abs(self.mean_dev_rel) if self.mean_dev_rel is not None else 0.0

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class StrengthReading:
    """某一层级的力度读数。

    力度比较口径（v1 基线，阈值在 ``spec/strength/default.json``，待甲方迭代）：

    - ``power``：当前段 ``|mean_dev_rel|``；
    - ``ratio_prev_same``：当前段 / 上一个**同向**段的力度比（>1 表示这一段更猛）；
    - ``ratio_prev_opposite``：当前段 / 上一个**反向**段的力度比；
    - ``state``：由 ratio_prev_same 分档（极强/强/中/弱/极弱/—）；
    - ``momentum``：段内 |MEAN_DEV| 逐根变化（增强/衰减/持平），沿用基础定义。
    """

    level: str
    direction: int
    power: float
    power_prev_same: Optional[float]
    ratio_prev_same: Optional[float]
    power_prev_opposite: Optional[float]
    ratio_prev_opposite: Optional[float]
    momentum: str
    state: str
    flags: Tuple[str, ...] = ()
    spec_version: str = ""

    @property
    def dir_text(self) -> str:
        return direction_text(self.direction)

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class StrengthProfile:
    """四层力度汇总。``resonance`` 是四层方向关系，不涉及阈值。"""

    as_of: str
    group_set: str
    levels: Dict[str, StrengthReading] = field(default_factory=dict)
    resonance: str = ""             # 四项同向 / 分歧 / 含无方向
    resonance_dir: int = 0          # 四项同向时的方向；否则 0
    alignment_with_shi: int = 0     # 与“势”同向的层级数（0–4，含势自身）
    composite: Optional[float] = None  # 综合力度分（维度层按评分规格计算）
    spec_version: str = ""
    notes: Tuple[str, ...] = ()

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


# ---------------------------------------------------------------------------
# 二、维度结果
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Signal:
    """可被选股/报告消费的信号。强度 0–100，置信度 0–1。"""

    signal_id: str
    dimension: str
    direction: int = 0
    strength: float = 0.0
    confidence: float = 0.0
    note: str = ""
    as_of: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass
class DimensionResult:
    """一个分析维度对单标的的完整产出。

    组合规则（选股层）：各维度只产出自己的 ``score`` 与 ``factors``，
    多维度加权在评分层完成；**维度之间不互相调用**。
    """

    dimension: str
    version: str = "0.0.0"
    status: DimensionStatus = DimensionStatus.OK
    as_of: str = ""
    score: Optional[float] = None          # 0–100，越高表示该维度技术状态越强（见口径文档）
    factors: Dict[str, float] = field(default_factory=dict)
    readings: Dict[str, Any] = field(default_factory=dict)
    signals: List[Signal] = field(default_factory=list)
    evidence: List[str] = field(default_factory=list)
    degraded: List[str] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)
    contract_version: int = CONTRACT_VERSION

    @property
    def ok(self) -> bool:
        return self.status in (DimensionStatus.OK, DimensionStatus.DEGRADED)

    def signal(self, signal_id: str) -> Optional[Signal]:
        for sig in self.signals:
            if sig.signal_id == signal_id:
                return sig
        return None

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


# ---------------------------------------------------------------------------
# 三、选股结果
# ---------------------------------------------------------------------------
@dataclass
class Candidate:
    """一个进入选股管线的标的（无论是否通过）。"""

    instrument: Instrument
    dimensions: Dict[str, DimensionResult] = field(default_factory=dict)
    score: Optional[float] = None
    rank: Optional[int] = None
    factors: Dict[str, float] = field(default_factory=dict)
    passed_rules: List[str] = field(default_factory=list)
    rejected_by: List[str] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)

    def dimension(self, dimension_id: str) -> Optional[DimensionResult]:
        return self.dimensions.get(dimension_id)

    @property
    def passed(self) -> bool:
        return not self.rejected_by

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass
class ScreenResult:
    """一次选股运行的结果。``rejected`` 只留摘要，完整明细在明细 CSV。"""

    spec_id: str
    spec_version: int
    as_of: str = ""
    universe_size: int = 0
    analyzed: int = 0
    selected: List[Candidate] = field(default_factory=list)
    rejected: List[Dict[str, Any]] = field(default_factory=list)
    degraded: List[str] = field(default_factory=list)
    manifest: Optional["RunManifest"] = None

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


# ---------------------------------------------------------------------------
# 四、运行清单
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RunManifest:
    """运行清单。报告底部必须能回答：什么版本、什么数据、什么规格、哪几段降级。"""

    run_id: str = ""
    started_at: str = ""
    finished_at: str = ""
    as_of: str = ""
    skill_version: str = ""
    contract_version: int = CONTRACT_VERSION
    spec_id: str = ""
    spec_version: int = 0
    dimension_versions: Dict[str, str] = field(default_factory=dict)
    factor_versions: Dict[str, str] = field(default_factory=dict)
    rule_versions: Dict[str, str] = field(default_factory=dict)
    capabilities_used: Tuple[str, ...] = ()
    data_sources: Tuple[str, ...] = ()
    code_fingerprint: str = ""
    data_fingerprint: str = ""
    degraded: Tuple[str, ...] = ()
    notes: Tuple[str, ...] = ()

    @property
    def run_date(self) -> str:
        return self.started_at[:10] if self.started_at else ""

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def new_run_id(prefix: str = "run") -> str:
    """可排序、可读的运行 id：``run-YYYYmmddTHHMMSS-短随机``。"""
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:6]}"


def code_fingerprint(package_dir: str) -> str:
    """代码指纹：包内 .py 文件按相对路径排序后哈希，用于复现与完整性闸门。"""
    import os
    from pathlib import Path

    from .interop import sha256_text

    root = Path(package_dir)
    parts: List[str] = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        parts.append(f"{rel}:{sha256_text(path.read_text(encoding='utf-8', errors='replace'))}")
    return sha256_text("\n".join(parts))


__all__ = [
    "DimensionStatus",
    "LevelReading",
    "SegmentPower",
    "StrengthReading",
    "StrengthProfile",
    "Signal",
    "DimensionResult",
    "Candidate",
    "ScreenResult",
    "RunManifest",
    "new_run_id",
    "code_fingerprint",
]
