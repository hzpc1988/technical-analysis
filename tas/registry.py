"""技能级注册表实例：所有插件类别的唯一挂载点。

**新增分析维度 / 因子 / 选股规则 / 报告段落 = 向这些注册表注册，不改核心代码。**

第三方包通过 entry point 接入（组名见下），例如::

    [project.entry-points."tas.dimensions"]
    fundamental = "fundamental_skill.dimension:register"

    [project.entry-points."tas.factors"]
    quality = "fundamental_skill.factors:register"

    [project.entry-points."tas.rules"]
    valuation = "fundamental_skill.rules:register"

    [project.entry-points."tas.report_sections"]
    valuation = "fundamental_skill.sections:register"

每个 entry point 的值必须是可调用对象，签名 ``register(registry)``。
"""
from __future__ import annotations

from .contracts.registry import Registry

#: 分析维度插件：技术面 / 基本面 / 基金指数 / 资金面…
DIMENSIONS: Registry = Registry("dimensions", entry_point_group="tas.dimensions")

#: 因子插件：可作为选股评分的截面因子
FACTORS: Registry = Registry("factors", entry_point_group="tas.factors")

#: 选股规则插件：硬过滤 / 否决
RULES: Registry = Registry("rules", entry_point_group="tas.rules")

#: 报告段落插件：维度自定义 HTML 段落
REPORT_SECTIONS: Registry = Registry("report_sections", entry_point_group="tas.report_sections")

ALL: dict = {
    "dimensions": DIMENSIONS,
    "factors": FACTORS,
    "rules": RULES,
    "report_sections": REPORT_SECTIONS,
}

__all__ = ["DIMENSIONS", "FACTORS", "RULES", "REPORT_SECTIONS", "ALL"]
