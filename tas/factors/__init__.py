"""因子层：可注册因子 + 截面归一化。

对外只暴露 ``Factor`` 协议、归一化函数与注册入口；
具体因子实现通过 ``tas.factors.technical`` / ``tas.factors.builtin`` 引用，
上层（评分层）只依赖注册表与 ``Factor.compute``，不 import 具体因子类。

L0 contracts ← L4 factors：因子只读 ``Candidate``，不取数、不联网、不写全局状态。
``__init__`` 不在 import 时做注册（由 ``tas.bootstrap`` 统一触发），避免循环依赖。
"""
from __future__ import annotations

from .base import Factor
from .builtin import BUILTIN_TECHNICAL_FACTORS, available_factors, bootstrap, register_builtin_factors
from .normalize import (
    MIN_SAMPLES,
    SUPPORTED_METHODS,
    cross_sectional,
    percentile_rank,
    winsorize,
)
from .technical import (
    BUILTIN_FACTOR_IDS,
    BarsSinceFlipShiFactor,
    BullAlignmentFactor,
    MomentumFactor,
    PowerRatioSameFactor,
    PowerRatioShiFactor,
    ShiDirectionFactor,
    TechnicalResonanceFactor,
    technical_factors,
)

__all__ = [
    "Factor",
    "MIN_SAMPLES",
    "SUPPORTED_METHODS",
    "percentile_rank",
    "winsorize",
    "cross_sectional",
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
    "register_builtin_factors",
    "available_factors",
    "bootstrap",
]
