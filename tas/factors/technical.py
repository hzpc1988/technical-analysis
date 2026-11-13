"""技术面内置因子：只读 ``Candidate.dimensions["technical"]`` 的读数，不取数、不联网。

读数来源（与 ``tas/report/API.md`` §4 的 readings 契约为准）：

- ``readings["levels"][level]`` = ``LevelReading.as_dict()``（方向/排列/本段根数…）
- ``readings["strength"]["levels"][level]`` = ``StrengthReading.as_dict()``（力度比/动量/状态）
- ``readings["strength"]["resonance"|"resonance_dir"]``
- ``readings["alignment"]`` = ``{"with_shi", "all_up", "all_down"}``

兼容：若 readings 缺项，会退回到 ``DimensionResult.factors`` 中**同语义的原值**
（如 ``resonance``/``shi_direction``/``power_ratio_same``/``bull_alignment``）。
注意 ``DimensionResult.factors["momentum"]`` 是 0–100 的状态分，与本模块
``technical.momentum``（增强=1/持平=0/衰减=-1 的均值）**不同口径**，因此不做该键回退。

所有取值一律防御式：缺维度、状态 unsupported/error、字段缺失或非数值 → ``None``，
**不抛异常、不用 0 冒充**。
"""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional

from ..contracts import Candidate, DimensionResult, DimensionStatus
from ..contracts.core import LEVELS
from .base import Factor

#: 段/势力度动量的字符串 → 分值
MOMENTUM_SCORES: Dict[str, float] = {"增强": 1.0, "持平": 0.0, "衰减": -1.0}

#: 多头排列的排列字符串（F > M > S）
BULL_PERM = "F>M>S"

#: 无效读数的状态：维度没实现或分析出错时不产出因子值
_INVALID_STATUS = (DimensionStatus.UNSUPPORTED, DimensionStatus.ERROR)


# ---------------------------------------------------------------------------
# 防御式读数小工具（全部返回 None 而不是抛异常）
# ---------------------------------------------------------------------------
def _as_mapping(value: Any) -> Dict[str, Any]:
    """把 dict / 带 ``as_dict()`` 的对象统一成 dict；其它返回空 dict。"""
    if isinstance(value, Mapping):
        return dict(value)
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        try:
            data = as_dict()
        except Exception:  # noqa: BLE001 - 读数坏掉按缺失处理，交给 None 语义
            return {}
        return dict(data) if isinstance(data, Mapping) else {}
    return {}


def _to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _to_int(value: Any) -> Optional[int]:
    num = _to_float(value)
    return int(num) if num is not None else None


def _technical_dimension(candidate: Candidate) -> Optional[DimensionResult]:
    """取技术面维度结果；缺失 / unsupported / error → None。"""
    dim = candidate.dimension("technical")
    if dim is None or dim.status in _INVALID_STATUS:
        return None
    return dim


def _readings(dim: DimensionResult) -> Dict[str, Any]:
    return _as_mapping(getattr(dim, "readings", None))


def _levels(readings: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """``readings["levels"]`` → ``{level: dict}``，只保留四个合法层级。"""
    raw = readings.get("levels")
    out: Dict[str, Dict[str, Any]] = {}
    if not isinstance(raw, Mapping):
        return out
    for level in LEVELS:
        item = _as_mapping(raw.get(level))
        if item:
            out[level] = item
    return out


def _strength(readings: Mapping[str, Any]) -> Dict[str, Any]:
    return _as_mapping(readings.get("strength"))


def _strength_levels(readings: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    return _levels_from(_strength(readings))


def _levels_from(container: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = container.get("levels")
    out: Dict[str, Dict[str, Any]] = {}
    if not isinstance(raw, Mapping):
        return out
    for level in LEVELS:
        item = _as_mapping(raw.get(level))
        if item:
            out[level] = item
    return out


def _alignment(readings: Mapping[str, Any]) -> Dict[str, Any]:
    return _as_mapping(readings.get("alignment"))


def _factor_value(dim: DimensionResult, key: str) -> Optional[float]:
    """维度自带因子的原值（精确 id 或短键）；非数值/NaN → None。"""
    factors = _as_mapping(getattr(dim, "factors", None))
    return _to_float(factors.get(key))


def _short_factor_value(dim: DimensionResult, key: str) -> Optional[float]:
    """同语义短键回退（维度层 factors 的 key 无 ``technical.`` 前缀）。"""
    return _factor_value(dim, key)


def _ratio(readings: Mapping[str, Any], level: str) -> Optional[float]:
    item = _strength_levels(readings).get(level) or {}
    return _to_float(item.get("ratio_prev_same"))


# ---------------------------------------------------------------------------
# 内置因子
# ---------------------------------------------------------------------------
class TechnicalResonanceFactor(Factor):
    """四层方向与「势」同向的层级数（0–4，含蓄势自身）。"""

    factor_id = "technical.resonance"
    dimension = "technical"
    direction = 1
    description = "四层方向与「势」同向的层级数（0–4，含蓄势自身）"

    def compute(self, candidate: Candidate) -> Optional[float]:
        dim = _technical_dimension(candidate)
        if dim is None:
            return None
        readings = _readings(dim)
        value = _to_int(_alignment(readings).get("with_shi"))
        if value is None:
            levels = _levels(readings)
            shi = _to_int((levels.get("势") or {}).get("direction"))
            if shi is not None:
                if shi == 0:
                    value = 0
                else:
                    value = sum(
                        1 for level in LEVELS if _to_int((levels.get(level) or {}).get("direction")) == shi
                    )
        if value is None:
            value = _to_int(_factor_value(dim, self.factor_id))
        if value is None:
            value = _to_int(_short_factor_value(dim, "resonance"))
        if value is None:
            return None
        return float(max(0, min(4, value)))


class ShiDirectionFactor(Factor):
    """势方向（−1 / 0 / +1）。"""

    factor_id = "technical.shi_direction"
    dimension = "technical"
    direction = 1
    description = "势方向（−1 向下 / 0 无方向 / +1 向上）"

    def compute(self, candidate: Candidate) -> Optional[float]:
        dim = _technical_dimension(candidate)
        if dim is None:
            return None
        readings = _readings(dim)
        value = _to_int((_levels(readings).get("势") or {}).get("direction"))
        if value is None:
            value = _to_int(_factor_value(dim, self.factor_id))
        if value is None:
            value = _to_int(_short_factor_value(dim, "shi_direction"))
        if value not in (-1, 0, 1):
            return None
        return float(value)


class PowerRatioSameFactor(Factor):
    """段层「当前段 / 上一个同向段」力度比；无前同向段 → None。"""

    factor_id = "technical.power_ratio_same"
    dimension = "technical"
    direction = 1
    description = "段层同向力度比（当前段 / 上一个同向段；无则缺失）"

    def compute(self, candidate: Candidate) -> Optional[float]:
        dim = _technical_dimension(candidate)
        if dim is None:
            return None
        readings = _readings(dim)
        value = _ratio(readings, "段")
        if value is None:
            value = _factor_value(dim, self.factor_id)
        if value is None:
            value = _short_factor_value(dim, "power_ratio_same")
        return value


class PowerRatioShiFactor(Factor):
    """势层「当前段 / 上一个同向段」力度比；无前同向段 → None。"""

    factor_id = "technical.power_ratio_shi"
    dimension = "technical"
    direction = 1
    description = "势层同向力度比（当前段 / 上一个同向段；无则缺失）"

    def compute(self, candidate: Candidate) -> Optional[float]:
        dim = _technical_dimension(candidate)
        if dim is None:
            return None
        readings = _readings(dim)
        value = _ratio(readings, "势")
        if value is None:
            value = _factor_value(dim, self.factor_id)
        if value is None:
            value = _short_factor_value(dim, "power_ratio_shi")
        return value


class MomentumFactor(Factor):
    """段 + 势力度动量均值（增强=1 / 持平=0 / 衰减=−1）。"""

    factor_id = "technical.momentum"
    dimension = "technical"
    direction = 1
    description = "段与势力度动量均值（增强=1 / 持平=0 / 衰减=−1；缺失层不计入）"

    def compute(self, candidate: Candidate) -> Optional[float]:
        dim = _technical_dimension(candidate)
        if dim is None:
            return None
        readings = _readings(dim)
        strength_levels = _strength_levels(readings)
        values = []
        for level in ("段", "势"):
            momentum = (strength_levels.get(level) or {}).get("momentum")
            if isinstance(momentum, str) and momentum in MOMENTUM_SCORES:
                values.append(MOMENTUM_SCORES[momentum])
        if values:
            return sum(values) / len(values)
        actual = _to_float(_factor_value(dim, self.factor_id))
        return actual


class BullAlignmentFactor(Factor):
    """四层 F>M>S 多头排列占比（0–1）。"""

    factor_id = "technical.bull_alignment"
    dimension = "technical"
    direction = 1
    description = "四层均线 F>M>S 多头排列占比（0–1）"

    def compute(self, candidate: Candidate) -> Optional[float]:
        dim = _technical_dimension(candidate)
        if dim is None:
            return None
        levels = _levels(_readings(dim))
        total = 0
        bull = 0
        for level in LEVELS:
            perm = (levels.get(level) or {}).get("perm")
            if not isinstance(perm, str) or not perm:
                continue
            total += 1
            if perm == BULL_PERM:
                bull += 1
        if total:
            return bull / float(total)
        value = _factor_value(dim, self.factor_id)
        if value is None:
            value = _short_factor_value(dim, "bull_alignment")
        return value


class BarsSinceFlipShiFactor(Factor):
    """势本段已经走了多少根（仅描述；赋权时按数值大者优先）。"""

    factor_id = "technical.bars_since_flip_shi"
    dimension = "technical"
    direction = 0
    description = "势本段根数（仅描述，不参与权重时忽略）"

    def compute(self, candidate: Candidate) -> Optional[float]:
        dim = _technical_dimension(candidate)
        if dim is None:
            return None
        shi = _levels(_readings(dim)).get("势") or {}
        value = _to_int(shi.get("bars_since_flip"))
        if value is None:
            value = _to_int(shi.get("window"))
        if value is None:
            value = _to_int(_factor_value(dim, self.factor_id))
        if value is None:
            value = _to_int(_short_factor_value(dim, "bars_since_flip_shi"))
        return float(value) if value is not None else None


#: 内置技术面因子（注册顺序 = 规格/清单默认顺序）
BUILTIN_TECHNICAL_FACTORS = (
    TechnicalResonanceFactor,
    ShiDirectionFactor,
    PowerRatioSameFactor,
    PowerRatioShiFactor,
    MomentumFactor,
    BullAlignmentFactor,
    BarsSinceFlipShiFactor,
)

#: 供测试/清单使用的 factor_id 列表
BUILTIN_FACTOR_IDS = tuple(cls.factor_id for cls in BUILTIN_TECHNICAL_FACTORS)


def technical_factors() -> list:
    """实例化内置技术面因子（无状态，可重复构造）。"""
    return [cls() for cls in BUILTIN_TECHNICAL_FACTORS]


__all__ = [
    "MOMENTUM_SCORES",
    "BULL_PERM",
    "TechnicalResonanceFactor",
    "ShiDirectionFactor",
    "PowerRatioSameFactor",
    "PowerRatioShiFactor",
    "MomentumFactor",
    "BullAlignmentFactor",
    "BarsSinceFlipShiFactor",
    "BUILTIN_TECHNICAL_FACTORS",
    "BUILTIN_FACTOR_IDS",
    "technical_factors",
]
