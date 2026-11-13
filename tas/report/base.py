"""报告层 · 段落基类、上下文与注册/兜底机制。

报告版面由“可注册段落”拼装（扩展点）：

1. 每个段落是一个 :class:`SectionRenderer` 子类实例，声明 ``section_id`` / ``title`` /
   ``order``，实现 ``render(ctx) -> str``（返回 **HTML 片段**，动态文本必须转义）；
2. 用 :func:`register_section` 注册到 :data:`tas.registry.REPORT_SECTIONS`；
   第三方维度包通过 entry point ``tas.report_sections`` 注册自己的段落；
3. 渲染时 :func:`render_section` 按 ``section_id`` 找渲染器，**找不到就走通用兜底**
   :class:`GenericSectionRenderer`（``generic.dimension``），把维度 evidence/factors/readings
   转成表格并标注“无专用渲染器（向下兼容）”；
4. 任何段落渲染异常都被 :func:`render_section` 兜住，只降级该段落，**绝不让整页报错**。

这样以后接基本面 / 基金 / 资金面时，新维度注册自己的段落即可，报告核心不改。
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .format import DASH, compact_value, esc, fmt_num, kv_table, table

if TYPE_CHECKING:  # 仅类型检查期引入，避免报告层 import 时拉起重型依赖
    from ..contracts.results import Candidate, DimensionResult, RunManifest

#: 通用兜底渲染器的 section_id（未注册的段落都落到它）。
GENERIC_SECTION_ID = "generic.dimension"

#: 渲染失败时的降级提示文案（报告层永不因此中断）。
_RENDER_FAILED = "段落渲染失败，已降级为通用提示；其余段落继续渲染。"

_ID_SAFE_RE = re.compile(r"[^0-9A-Za-z._-]+")


# ---------------------------------------------------------------------------
# 上下文与渲染器基类
# ---------------------------------------------------------------------------
@dataclass
class SectionContext:
    """一个段落的渲染输入。只读契约字段，不假设 dict 里有额外键。"""

    section_id: str
    title: str = ""
    candidate: Optional["Candidate"] = None
    dimension: Optional["DimensionResult"] = None
    readings: Dict[str, Any] = field(default_factory=dict)  # technical 维度 readings
    manifest: Optional["RunManifest"] = None
    spec: object | None = None
    options: Dict[str, Any] = field(default_factory=dict)


class SectionRenderer(ABC):
    """报告段落渲染器协议。子类必须实现 :meth:`render`。"""

    #: 稳定段落 id，写进注册表；形如 ``global.header`` / ``technical.summary``。
    section_id: str = ""
    #: 段落标题（空串表示该段落自绘标题，例如页头）。
    title: str = ""
    #: 排序权重（小在前）；报告编排按此排序同类段落。
    order: int = 100
    #: 元信息：注册表会收录，运行清单/插件面板可展示。
    version: str = "1.0.0"
    display_name: str = ""
    description: str = ""

    @abstractmethod
    def render(self, ctx: SectionContext) -> str:
        """返回 HTML 片段。动态文本必须 ``html.escape``（用 :func:`tas.report.format.esc`）。"""


# ---------------------------------------------------------------------------
# 注册（幂等）
# ---------------------------------------------------------------------------
def _registry():
    """延迟取注册表，避免 import ``tas.report`` 时拉起 contracts/numpy。"""
    from ..registry import REPORT_SECTIONS

    return REPORT_SECTIONS


def register_section(
    renderer: SectionRenderer,
    *,
    registry: Any = None,
    replace: bool = False,
) -> bool:
    """把一个段落渲染器注册进 ``REPORT_SECTIONS``；已注册则跳过（幂等）。

    返回 ``True`` 表示本次真的注册了，``False`` 表示已存在被跳过。
    """
    section_id = getattr(renderer, "section_id", "")
    if not section_id:
        raise ValueError("SectionRenderer 必须声明非空 section_id")
    reg = registry if registry is not None else _registry()
    if section_id in reg and not replace:
        return False
    reg.register(section_id, renderer, replace=replace)
    return True


def resolve_renderer(section_id: str) -> SectionRenderer:
    """按 section_id 找渲染器；未注册 → 通用兜底渲染器（绝不放回 None）。"""
    registry = _registry()
    try:
        found = registry.maybe(section_id)
    except Exception:  # noqa: BLE001 - 注册表异常不应阻断报告
        found = None
    if isinstance(found, SectionRenderer):
        return found
    try:
        fallback = registry.maybe(GENERIC_SECTION_ID)
    except Exception:  # noqa: BLE001
        fallback = None
    if isinstance(fallback, SectionRenderer):
        return fallback
    return GenericSectionRenderer()


# ---------------------------------------------------------------------------
# 渲染入口：包 section + 异常兜底
# ---------------------------------------------------------------------------
def _safe_id(section_id: Any) -> str:
    return _ID_SAFE_RE.sub("-", str(section_id or "section")).strip("-") or "section"


def render_failure_note(exc: BaseException) -> str:
    """段落异常 → 安全 HTML 提示（不带 traceback，不泄漏内部对象）。"""
    return (
        '<div class="degraded-box">'
        f"<strong>段落降级</strong>：{esc(_RENDER_FAILED)}"
        f"（{esc(type(exc).__name__)}: {esc(exc)}）"
        "</div>"
    )


def render_section(ctx: SectionContext) -> str:
    """渲染一个段落，返回完整 ``<section>`` 块。

    - 标题优先用 ``ctx.title``，否则用渲染器自带的 ``title``；
    - 渲染器抛异常时降级为可见提示块，不影响其它段落。
    """
    renderer = resolve_renderer(ctx.section_id)
    title = ctx.title or getattr(renderer, "title", "") or ""
    try:
        body = renderer.render(ctx)
    except Exception as exc:  # noqa: BLE001 - 单个段落失败必须被兜住
        body = render_failure_note(exc)
    if body is None:
        body = f'<p class="dash">{DASH}</p>'
    safe_id = _safe_id(ctx.section_id)
    heading = f"<h2>{esc(title)}</h2>" if title else ""
    return (
        f'<section id="sec-{safe_id}" class="sec sec-{safe_id}" '
        f'data-section="{esc(ctx.section_id)}">{heading}{body}</section>'
    )


# ---------------------------------------------------------------------------
# 通用兜底渲染器
# ---------------------------------------------------------------------------
def _get(obj: Any, key: str, default: Any = None) -> Any:
    """兼容 dict / dataclass / 普通对象的安全取值。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _dimension_dict(dim: Any) -> Dict[str, Any]:
    if dim is None:
        return {}
    if isinstance(dim, dict):
        return dim
    as_dict = getattr(dim, "as_dict", None)
    if callable(as_dict):
        try:
            data = as_dict()
            if isinstance(data, dict):
                return data
        except Exception:  # noqa: BLE001 - 展示用途，失败就走属性取值
            pass
    return {}


class GenericSectionRenderer(SectionRenderer):
    """通用兜底渲染器：未注册的 section_id 由它接住。

    把维度 ``evidence`` / ``factors`` / ``readings`` 前几层转成表格，并明确标注
    “无专用渲染器（向下兼容）”。它不假设任何具体维度存在，因此对将来的基本面 /
    基金 / 资金面段落天然可用。
    """

    section_id = GENERIC_SECTION_ID
    title = "补充读数（通用兜底）"
    order = 900
    display_name = "通用兜底段落"
    description = "未注册专用渲染器时的向下兼容展示：evidence / factors / readings。"

    def render(self, ctx: SectionContext) -> str:
        parts: List[str] = [
            '<p class="note">该段落无专用渲染器（向下兼容）：已使用通用兜底渲染。</p>'
        ]
        dim = self._pick_dimension(ctx)
        if dim is not None:
            parts.extend(self._render_dimension(ctx, dim))
        elif ctx.readings:
            parts.append("<h3>读数</h3>")
            parts.append(self._render_readings(ctx.readings))
        else:
            parts.append(
                '<p class="dash">没有可用的维度数据（维度未实现、未参与分析或数据降级）。</p>'
            )
        return "".join(parts)

    # -- 内部 ---------------------------------------------------------------
    @staticmethod
    def _pick_dimension(ctx: SectionContext) -> Any:
        """按 section_id 前缀找维度；找不到时退回候选的第一个维度。"""
        if ctx.dimension is not None:
            return ctx.dimension
        candidate = ctx.candidate
        dimensions = _get(candidate, "dimensions", {}) or {}
        if not isinstance(dimensions, dict) or not dimensions:
            return None
        prefix = str(ctx.section_id or "").split(".", 1)[0]
        if prefix in dimensions:
            return dimensions[prefix]
        return next(iter(dimensions.values()))

    @staticmethod
    def _render_dimension(ctx: SectionContext, dim: Any) -> List[str]:
        data = _dimension_dict(dim)
        status = _get(dim, "status", data.get("status", DASH))
        status_text = getattr(status, "text", None) or _status_text(status)
        rows = [
            ["维度", _get(dim, "dimension", data.get("dimension", DASH))],
            ["版本", _get(dim, "version", data.get("version", DASH))],
            ["状态", status_text],
            ["数据截止", _get(dim, "as_of", data.get("as_of", DASH))],
            ["评分", fmt_num(_get(dim, "score", data.get("score")))],
        ]
        parts: List[str] = ["<h3>维度概览</h3>", kv_table(rows)]

        evidence = _get(dim, "evidence", data.get("evidence", [])) or []
        evidence_list = [str(item) for item in evidence if str(item).strip()]
        parts.append("<h3>证据</h3>")
        if evidence_list:
            items = "".join(f"<li>{esc(item)}</li>" for item in evidence_list)
            parts.append(f'<ul class="evidence">{items}</ul>')
        else:
            parts.append('<p class="dash">无证据条目。</p>')

        degraded = _get(dim, "degraded", data.get("degraded", [])) or []
        degraded_list = [str(item) for item in degraded if str(item).strip()]
        if degraded_list:
            items = "".join(f"<li>{esc(item)}</li>" for item in degraded_list)
            parts.append(
                '<div class="degraded-box"><strong>数据降级提示</strong>'
                f"<ul>{items}</ul></div>"
            )

        factors = _get(dim, "factors", data.get("factors", {})) or {}
        if isinstance(factors, dict) and factors:
            parts.append("<h3>因子</h3>")
            parts.append(
                table(
                    ["因子", "值"],
                    [[name, fmt_num(value)] for name, value in sorted(factors.items())],
                )
            )

        readings = _get(dim, "readings", data.get("readings", {})) or {}
        if isinstance(readings, dict) and readings:
            parts.append("<h3>读数（顶层）</h3>")
            parts.append(GenericSectionRenderer._render_readings(readings))
        return parts

    @staticmethod
    def _render_readings(readings: Dict[str, Any]) -> str:
        rows = [
            [str(key), compact_value(value)]
            for key, value in list(readings.items())[:12]
        ]
        return table(["键", "值"], rows)


def _status_text(status: Any) -> str:
    value = getattr(status, "value", status)
    try:
        value = str(value)
    except Exception:  # noqa: BLE001
        return DASH
    return {
        "ok": "正常",
        "degraded": "降级",
        "unsupported": "未实现",
        "error": "错误",
    }.get(value, value or DASH)


__all__ = [
    "GENERIC_SECTION_ID",
    "SectionContext",
    "SectionRenderer",
    "GenericSectionRenderer",
    "register_section",
    "resolve_renderer",
    "render_section",
    "render_failure_note",
]
