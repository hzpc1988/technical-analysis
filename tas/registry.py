"""技能级注册表实例：维度与报告段落的唯一挂载点。

**新增分析维度 / 报告段落 = 向这些注册表注册，不改核心代码。**

第三方包通过 entry point 接入（组名见下），例如::

    [project.entry-points."tas.dimensions"]
    fundamental = "fundamental_skill.dimension:register"

    [project.entry-points."tas.report_sections"]
    valuation = "fundamental_skill.sections:register"

每个 entry point 的值必须是可调用对象，签名 ``register(registry)``。
"""
from __future__ import annotations

from .contracts.registry import Registry

#: 分析维度插件：技术面 / 基本面 / 基金指数 / 资金面…
DIMENSIONS: Registry = Registry("dimensions", entry_point_group="tas.dimensions")

#: 报告段落插件：维度自定义 HTML 段落
REPORT_SECTIONS: Registry = Registry("report_sections", entry_point_group="tas.report_sections")

ALL: dict = {
    "dimensions": DIMENSIONS,
    "report_sections": REPORT_SECTIONS,
}

__all__ = ["DIMENSIONS", "REPORT_SECTIONS", "ALL"]
