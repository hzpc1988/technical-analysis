"""报告层（L6）：单文件 HTML 报告 + 终端摘要 + 可注册段落。

对外入口（与 ``tas/report/API.md`` §7 一致）::

    from tas.report import render_report, render_text, SectionContext, register_builtin_sections

- :func:`render_report`：生成单文件 HTML（单标的 / 选股结果两形态）；
- :func:`render_text`：CLI 用的终端摘要（≤ 40 行、无 emoji）；
- :class:`SectionContext`：段落渲染上下文；
- :func:`register_builtin_sections`：幂等注册内置段落，供 bootstrap 调用。

**import 本包不做重活**：HTML/段落/格式化模块全部按需导入（函数内延迟），
避免报告层在解释器启动阶段拉起 numpy/pandas，也避免与维度插件的循环依赖。
"""
from __future__ import annotations

from typing import Any, List, Optional

from .base import SectionContext, SectionRenderer

__all__ = [
    "render_report",
    "render_text",
    "register_builtin_sections",
    "SectionContext",
    "SectionRenderer",
]


def render_report(
    items: Any,
    out_path: Any,
    *,
    manifest: Any = None,
    spec: Any = None,
    title: str = "",
    generated_at: Optional[str] = None,
    csv_path: Optional[str] = None,
) -> Any:
    """生成单文件 HTML 报告（延迟导入实现，签名见 :func:`tas.report.html.render_report`）。"""
    from .html import render_report as _impl

    return _impl(
        items,
        out_path,
        manifest=manifest,
        spec=spec,
        title=title,
        generated_at=generated_at,
        csv_path=csv_path,
    )


def render_text(candidate: Any) -> str:
    """把单个候选标的渲染成终端摘要文本（延迟导入实现）。"""
    from .text import render_text as _impl

    return _impl(candidate)


def register_builtin_sections(registry: Any = None) -> List[str]:
    """幂等注册内置报告段落 + 通用兜底渲染器；返回本次新增的 section_id。"""
    from .sections import register_builtin_sections as _impl

    return _impl(registry=registry)
