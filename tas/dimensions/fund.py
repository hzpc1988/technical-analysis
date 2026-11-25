"""预留维度 · 基金 / 指数分析（planned）。

覆盖两类对象，接入时按品种路由：

- **指数**：指数本身的估值/点位/成分分析，偏“指数投资分析”；
- **基金（含 ETF）**：基金档案、跟踪误差、费率、规模、持仓穿透，偏“选基”。

两者共用 ``FundProfile`` / ``IndexMembership`` 契约与 ``ProviderHub`` 能力协商。
当前返回 ``unsupported``，不产出假数据。
"""
from __future__ import annotations

from ..contracts import Capability
from .base import PlannedDimension


class FundDimension(PlannedDimension):
    dimension_id = "fund"
    display_name = "基金指数"
    version = "0.0.0"
    description = "指数与基金（ETF/场外）的档案、估值、跟踪与持仓分析，接入后参与选基/选指数。"
    required_capabilities = (Capability.FUND_PROFILE, Capability.INDEX_MEMBERS)
    report_sections = ("fund.summary",)
    roadmap = (
        "需要：① FundProfile 供应方（类型/经理/跟踪指数/费率/规模）；② IndexMembers 供应方（成分与权重）；"
        "③ 基金评价口径文档；④ 与『指数投资分析』技能通过 JSON 契约组合。"
    )
