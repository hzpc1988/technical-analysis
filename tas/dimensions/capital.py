"""预留维度 · 资金面分析（planned）。

接入时需要：``CapitalFlowProvider``（北向 / 融资融券 / 主力净流入 / 龙虎榜等窗口聚合）、
资金面口径文档（窗口、单位、PIT 可见时点）。
当前返回 ``unsupported``，不产出假数据。
"""
from __future__ import annotations

from ..contracts import Capability
from .base import PlannedDimension


class CapitalDimension(PlannedDimension):
    dimension_id = "capital"
    display_name = "资金面"
    version = "0.0.0"
    description = "北向、融资融券、主力资金等资金行为分析；当前仅占位。"
    required_capabilities = (Capability.CAPITAL_FLOWS,)
    report_sections = ("capital.summary",)
    roadmap = (
        "需要：① CapitalFlow 供应方（统一窗口与单位）；② PIT 可见时点规则；"
        "③ 资金面因子（净流入强度/持续性/拥挤度）；④ 与量价因子的正交化口径。"
    )
