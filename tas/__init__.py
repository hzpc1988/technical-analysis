"""TAS · 技术面分析与选股技能（Technical Analysis & Selection）。

七层架构，自下而上：

    L0 契约层   contracts/    对象、能力、结果、注册表、JSON 互操作
    L1 数据层   data/         行情/未来基本面/资金面/基金档案的供应方与缓存（PIT）
    L2 计算内核 engine/       均线、分型笔段势、方向、离差、力度、复核三路互证
    L3 维度插件 dimensions/   技术面（已实现）；基本面/基金/资金面（planned 占位）
    L4 因子信号 factors/      可注册因子（截面归一分位）
    L5 选股管线 screening/    声明式规格 → 硬过滤 → 评分 → 排序 → 结果
    L6 报告编排 report/       单文件 HTML，维度可注册报告段落
    L7 技能接口 SKILL.md / cli.py / 触发词路由

依赖规则：**只能向下依赖**。contracts 不 import 任何上层；engine 只 import contracts；
dimensions 可 import engine/factors；screening/report 可 import 全部下层；
插件通过注册表接入，核心代码不为任何单一维度写死分支。

> 本技能只做指标计算、读数、排序与筛选；不构成投资建议。
"""
from __future__ import annotations

from .version import CONTRACT_VERSION, SKILL_VERSION

__version__ = SKILL_VERSION

__all__ = ["SKILL_VERSION", "CONTRACT_VERSION", "__version__"]
