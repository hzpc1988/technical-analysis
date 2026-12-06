"""TAS · 技术面分析技能（Technical Analysis）。只做三个技术条件：

    条件一：均线组方向及力度（分型/笔/段/势 · 9 组均线 · 方向 · 8 类 · 离差 · 段级力度）
    条件二：背离（参考公式基准；底原式 + 顶镜像）
    条件三：均线多头及空头（参考 JX 条件；多头原式 + 空头镜像）

架构（自下而上，只允许向下依赖）：

    L0 契约层   contracts/    对象、能力、结果、注册表、JSON 互操作
    L1 数据层   data/         行情供应方、清洗、缓存、取数门面（PIT）
    L2 计算内核 engine/       均线、分型笔段势、方向、离差、力度、背离、均线多头
    L3 维度插件 dimensions/   技术面（已实现）；基本面/基金/资金面（planned 占位）
    L6 报告编排 report/       单文件 HTML，维度可注册报告段落
    L7 技能接口 skill/ / cli.py / 触发词路由
    旁路        validation/   离线验证（事件研究），不参与运行路径

> 只做指标计算与读数；不评分、不选股、不预测收益，不构成投资建议。
"""
from __future__ import annotations

from .version import CONTRACT_VERSION, SKILL_VERSION

__version__ = SKILL_VERSION

__all__ = ["SKILL_VERSION", "CONTRACT_VERSION", "__version__"]
