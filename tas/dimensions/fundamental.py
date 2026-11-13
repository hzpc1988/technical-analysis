"""预留维度 · 基本面分析与选股（planned）。

接口已冻结，实现等待第二期。接入时需要的新增件（核心代码无需改动）：

1. 数据：一个 ``FundamentalProvider``（实现 ``tas/contracts/capabilities.py`` 的协议），
   提供 **PIT 可见** 的财报快照（``report_date`` = 公告可见日，不是报告期）；
2. 维度：本文件替换为真实实现（估值/质量/成长/现金流因子 + 分位）；
3. 选股：``spec/selection/*.json`` 里把 ``fundamental.enabled`` 置 true 并给权重；
4. 报告：注册 ``fundamental.*`` 报告段落渲染器（``tas.report.sections`` 的注册表）。

在这四件齐备前，本维度一律返回 ``unsupported``，不输出任何“看起来像结论”的数字。
"""
from __future__ import annotations

from ..contracts import Capability
from .base import PlannedDimension


class FundamentalDimension(PlannedDimension):
    dimension_id = "fundamental"
    display_name = "基本面"
    version = "0.0.0"
    description = "财报与派生指标（估值/质量/成长/现金流），PIT 口径，接入后参与多维度选股。"
    required_capabilities = (Capability.FUNDAMENTALS,)
    report_sections = ("fundamental.summary",)
    roadmap = (
        "需要：① 财报字段契约（以公告可见日为 PIT 截止）；② 估值/质量/成长因子与分位；"
        "③ 基本面口径文档（字段、TTM、报告期与可见日规则）。"
    )
