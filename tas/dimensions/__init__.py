"""维度插件层：技术面（已实现）+ 基本面/基金指数/资金面（planned 预留）。

对外只暴露 ``AnalysisDimension`` 协议、``DimensionContext`` 与注册入口；
``technical`` 仅通过 ``tas.dimensions.technical:TechnicalDimension`` 引用，
避免上层 import 具体实现（便于以后替换/并行开发）。
"""
from __future__ import annotations

from .base import (
    AnalysisDimension,
    DimensionContext,
    PlannedDimension,
    clamp,
    direction_summary,
    make_result,
    weighted_score,
)

__all__ = [
    "AnalysisDimension",
    "DimensionContext",
    "PlannedDimension",
    "make_result",
    "clamp",
    "weighted_score",
    "direction_summary",
]
