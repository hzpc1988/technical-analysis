"""技能启动：注册内置插件 + 发现第三方插件。**幂等**，任何入口调用一次即可。

单次启动 = 注册 4 类插件（维度/因子/规则/报告段落），若安装了第三方技能包，
再通过 entry point 自动发现它们：

- ``tas.dimensions``      新分析维度（基本面 / 基金指数 / 资金面 / 宏观…）
- ``tas.factors``         新因子
- ``tas.rules``           新选股规则
- ``tas.report_sections`` 新报告段落
- ``tas.providers``       新数据供应方（由 ``ProviderHub.discover_plugins()`` 负责）

启动只做“注册”，不做任何网络请求、不读行情；CLI/管线各自决定何时取数。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .registry import ALL, DIMENSIONS, FACTORS, REPORT_SECTIONS, RULES
from .version import CONTRACT_VERSION, SKILL_VERSION, SPEC_API_VERSION

_bootstrapped = False


def bootstrap(discover: bool = True) -> Dict[str, Any]:
    """幂等注册全部内置插件并发现第三方插件；返回本次注册结果摘要。"""
    global _bootstrapped
    summary: Dict[str, Any] = {
        "dimensions": [],
        "factors": [],
        "rules": [],
        "report_sections": [],
        "discovered": [],
        "errors": [],
        "already": _bootstrapped,
        "versiones": {
            "skill": SKILL_VERSION,
            "contract": CONTRACT_VERSION,
            "spec_api": SPEC_API_VERSION,
        },
    }
    if not _bootstrapped:
        _register_builtin(summary)
        _bootstrapped = True
    if discover:
        for name, registry in ALL.items():
            try:
                new_keys = registry.discover()
                summary[name].extend(k for k in new_keys if k not in summary[name])
                summary["discovered"].extend(f"{name}:{key}" for key in new_keys)
                summary["errors"].extend(getattr(registry, "last_discovery_errors", []))
            except Exception as exc:  # noqa: BLE001 - 插件发现失败不阻断主链路
                summary["errors"].append(f"{name}: 第三方插件发现失败：{type(exc).__name__}: {exc}")
    return summary


def _register_builtin(summary: Dict[str, Any]) -> None:
    from .dimensions.builtin import register_builtins

    summary["dimensions"].extend(register_builtins())

    try:
        from .factors.builtin import register_builtin_factors

        summary["factors"].extend(register_builtin_factors() or [])
    except ImportError:  # 开发期模块缺失不应让 CLI 整体不可用
        pass

    try:
        from .screening.rules import register_builtin_rules

        summary["rules"].extend(register_builtin_rules() or [])
    except ImportError:
        pass

    try:
        from .report.sections import register_builtin_sections

        summary["report_sections"].extend(register_builtin_sections() or [])
    except ImportError:
        pass


def status() -> Dict[str, Any]:
    """当前注册表快照（`tas dimensions` / `tas selftest` / 运行清单使用）。"""
    return {
        "skill_version": SKILL_VERSION,
        "contract_version": CONTRACT_VERSION,
        "spec_api_version": SPEC_API_VERSION,
        "registries": {
            "dimensions": DIMENSIONS.snapshot(),
            "factors": FACTORS.snapshot(),
            "rules": RULES.snapshot(),
            "report_sections": REPORT_SECTIONS.snapshot(),
        },
    }


def reset_for_tests() -> None:
    """仅测试用：清空注册表并允许重新 bootstrap。"""
    global _bootstrapped
    for registry in ALL.values():
        registry.clear()
    _bootstrapped = False


__all__ = ["bootstrap", "status", "reset_for_tests"]
