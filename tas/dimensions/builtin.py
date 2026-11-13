"""维度注册入口：内置维度 + 第三方插件发现。

本仓库内的四个维度：技术面（available）+ 基本面/基金指数/资金面（planned 占位）。
以后第二期开发时，只需替换对应 ``PlannedDimension`` 为真实实现，或在第三方包里注册新维度。
"""
from __future__ import annotations

from typing import List

from ..registry import DIMENSIONS
from .base import AnalysisDimension
from .capital import CapitalDimension
from .fund import FundDimension
from .fundamental import FundamentalDimension
from .technical import TechnicalDimension

#: 内置维度（注册顺序 = 报告默认顺序）
BUILTIN_DIMENSIONS: tuple = (
    TechnicalDimension,
    FundamentalDimension,
    FundDimension,
    CapitalDimension,
)


def register_builtins(registry=None) -> List[str]:
    """幂等注册内置维度。已注册的跳过，返回本次实际注册的 key。"""
    registry = registry or DIMENSIONS
    added: List[str] = []
    for cls in BUILTIN_DIMENSIONS:
        instance = cls()
        if instance.dimension_id in registry:
            continue
        registry.register(instance.dimension_id, instance)
        added.append(instance.dimension_id)
    return added


def bootstrap(discover: bool = True) -> List[str]:
    """注册内置 + 发现第三方维度插件（entry point group ``tas.dimensions``）。"""
    added = register_builtins()
    if discover:
        added.extend(DIMENSIONS.discover())
    return added


def get(dimension_id: str) -> AnalysisDimension:
    return DIMENSIONS.get(dimension_id)


def available_dimensions(registry=None) -> dict:
    """``{id: status}``，给 CLI ``dimensions`` 子命令与规格校验用。"""
    registry = registry or DIMENSIONS
    return {key: registry.describe(key).get("status", "available") for key in registry.keys()}


__all__ = [
    "BUILTIN_DIMENSIONS",
    "register_builtins",
    "bootstrap",
    "get",
    "available_dimensions",
]
