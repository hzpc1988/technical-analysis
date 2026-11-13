"""因子注册入口：内置技术面因子 + 第三方插件发现。

本仓库内置 7 个技术面因子（见 :mod:`tas.factors.technical`）；第三方因子通过
entry point group ``tas.factors`` 声明 ``register(registry)`` 即可接入，核心代码不改。
"""
from __future__ import annotations

from typing import List

from ..registry import FACTORS
from .technical import BUILTIN_TECHNICAL_FACTORS, technical_factors


def register_builtin_factors(registry=None) -> List[str]:
    """幂等注册内置因子；已注册的跳过，返回本次实际注册的 id 列表。"""
    target = registry if registry is not None else FACTORS
    added: List[str] = []
    for factor in technical_factors():
        if factor.factor_id in target:
            continue
        target.register(factor.factor_id, factor)
        added.append(factor.factor_id)
    return added


def bootstrap(discover: bool = True) -> List[str]:
    """注册内置因子并发现第三方插件（entry point group ``tas.factors``）。"""
    added = register_builtin_factors()
    if discover:
        added.extend(FACTORS.discover())
    return added


def get(factor_id: str, registry=None):
    """按 id 取已注册因子实例。"""
    target = registry if registry is not None else FACTORS
    return target.get(factor_id)


def available_factors(registry=None) -> dict:
    """``{factor_id: direction}``，给 CLI ``dimensions``/自检与规格校验用。"""
    target = registry if registry is not None else FACTORS
    return {key: target.describe(key).get("direction", 1) for key in target.keys()}


__all__ = [
    "BUILTIN_TECHNICAL_FACTORS",
    "register_builtin_factors",
    "bootstrap",
    "get",
    "available_factors",
]
