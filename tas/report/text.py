"""报告层 · 终端摘要（CLI ``analyze`` 调用）。

风格克制：纯文本、无 emoji、无颜色控制符；中文对齐只用普通空格；**行数 ≤ 40**。

内容（与 ``tas/report/API.md`` §6 一致）：

- 标的与数据截止日；
- 四层方向；
- 共振与段/势力度状态、同向力度比；
- 背离与均线多头条件；
- 关键证据 3–5 条；
- 降级提示（若有必须显示；无则显示“无”）；
- 合成数据提示（若 ``candidate.meta["data_synthetic"]`` 为真，必须显式可见）。

只描述技术状态，不出现任何买卖建议措辞。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..contracts.core import LEVELS, direction_text
from .format import DASH, fmt_int, fmt_num, fmt_ratio, fmt_text

#: 终端摘要最大行数（CLI 版面约束）。
MAX_TEXT_LINES = 40
#: 关键证据最多展示条数。
MAX_EVIDENCE_LINES = 5
#: 单条证据/降级项在终端里的截断长度（避免一行过长）。
_CLIP_CHARS = 88


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _clip(text: str, limit: int = _CLIP_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)] + "…"


def _line(label: str, value: str) -> str:
    """``标签: 值``，标签按普通空格补齐（中文按两字符视觉宽度粗略补一格即可）。"""
    return f"{label:<8}: {value}"


def _num_or_none(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def render_text(candidate: Any) -> str:
    """把单个候选标的渲染成终端摘要文本（以换行结尾，≤ 40 行）。"""
    technical = _get(candidate, "dimensions", {})
    technical = technical.get("technical") if isinstance(technical, dict) else None
    readings = _get(technical, "readings")
    readings = readings if isinstance(readings, dict) else {}
    levels = _get(readings, "levels")
    levels = levels if isinstance(levels, dict) else {}
    strength = _get(readings, "strength")
    strength = strength if isinstance(strength, dict) else {}
    strength_levels = _get(strength, "levels")
    strength_levels = strength_levels if isinstance(strength_levels, dict) else {}

    lines: List[str] = ["TAS 技术面分析摘要"]
    if _get(_get(candidate, "meta"), "data_synthetic", False):
        lines.append("[合成数据] 本摘要基于合成/演示数据，仅用于功能验证，不代表真实行情。")

    # 标的与数据截止日
    instrument = _get(candidate, "instrument")
    display = fmt_text(_get(instrument, "display"), fmt_text(_get(instrument, "symbol")))
    kind = fmt_text(_get(_get(instrument, "kind"), "text"), DASH)
    market = fmt_text(_get(_get(instrument, "market"), "text"), DASH)
    lines.append(_line("标的", f"{display}  品种 {kind}  市场 {market}"))
    lines.append(_line("数据截止", _cutoff_text(candidate, readings, technical)))

    # 四层方向
    direction_parts: List[str] = []
    for level in LEVELS:
        level_reading = levels.get(level)
        direction_parts.append(f"{level} {_direction_text(_get(level_reading, 'direction', 0))}")
    lines.append(_line("四层方向", " | ".join(direction_parts)))

    # 三组都查（第1组=默认/标准，第2组=2倍，第3组=4倍）
    groups = readings.get("groups")
    if isinstance(groups, dict) and groups:
        for index, group in enumerate(("第1组", "第2组", "第3组")):
            item = groups.get(group)
            if not isinstance(item, dict):
                continue
            group_levels = item.get("levels") if isinstance(item.get("levels"), dict) else {}
            group_strength = item.get("strength") if isinstance(item.get("strength"), dict) else {}
            group_strength_levels = group_strength.get("levels") if isinstance(group_strength.get("levels"), dict) else {}
            parts = " · ".join(
                f"{level}{_direction_text(_get(group_levels.get(level), 'direction', 0))}" for level in LEVELS
            )
            states = []
            for level in ("段", "势"):
                s = group_strength_levels.get(level)
                if isinstance(s, dict):
                    states.append(f"{level}{fmt_text(s.get('state'), DASH)}")
            status = fmt_text(item.get("status"), "ok")
            invalid = [str(x) for x in (item.get("invalid_levels") or [])]
            if invalid:
                states.append("无方向：" + "、".join(invalid))
            if status != "ok":
                states.append(f"状态 {status}")
            value = f"{fmt_text(item.get('label'), group)}：{parts}" + (f"；{' · '.join(states)}" if states else "")
            lines.append(_line("三组方向" if index == 0 else "", value))

    # 共振
    resonance = fmt_text(_get(strength, "resonance"), DASH)
    with_shi = _get(strength, "alignment_with_shi")
    if with_shi is None:
        alignment = _get(readings, "alignment")
        with_shi = _get(alignment, "with_shi")
    lines.append(_line("共振", f"{resonance}（与势同向 {fmt_int(with_shi)}/4）"))

    # 均线多头（参考 JX 条件）
    alignment = _get(readings, "ma_alignment")
    align_levels = _get(alignment, "levels") if isinstance(alignment, dict) else {}
    align_levels = align_levels if isinstance(align_levels, dict) else {}
    align_active = [name for name, item in align_levels.items() if isinstance(item, dict) and item.get("active")]
    lines.append(_line("均线多头", "、".join(align_active) if align_active else "无（32N/64N/128N/256N）"))

    # 力度比较之背离（参考公式 + 镜像顶背离扩展）
    divergences = _get(readings, "divergences")
    div_levels = _get(divergences, "levels") if isinstance(divergences, dict) else {}
    div_levels = div_levels if isinstance(div_levels, dict) else {}
    bottom = [name for name, item in div_levels.items() if isinstance(item, dict) and item.get("direction") == "bottom" and item.get("active")]
    top = [name for name, item in div_levels.items() if isinstance(item, dict) and item.get("direction") == "top" and item.get("active")]
    div_text = f"底背离 {'、'.join(bottom) if bottom else '无'}；顶背离 {'、'.join(top) if top else '无'}"
    summary_payload = _get(readings, "divergence_summary")
    if isinstance(summary_payload, dict) and summary_payload.get("active_count") is not None:
        div_text += f"（共 {summary_payload.get('active_count')} 档）"
    lines.append(_line("背离", div_text))

    # 段/势 力度状态与同向力度比
    strength_parts: List[str] = []
    for level in ("段", "势"):
        reading = strength_levels.get(level)
        if reading is None:
            strength_parts.append(f"{level} {DASH}")
            continue
        state = fmt_text(_get(reading, "state"))
        ratio = fmt_ratio(_get(reading, "ratio_prev_same"))
        momentum = fmt_text(_get(reading, "momentum"))
        strength_parts.append(f"{level} 状态 {state} · 同向比 {ratio} · 动量 {momentum}")
    lines.append(_line("力度要点", "；".join(strength_parts)))

    # 关键证据（最多 5 条）
    evidence = [
        fmt_text(item, "") for item in _as_list(_get(technical, "evidence"))
    ]
    evidence = [item for item in evidence if item]
    lines.append(_line("关键证据", ""))
    if evidence:
        for index, item in enumerate(evidence[:MAX_EVIDENCE_LINES], start=1):
            lines.append(f"  {index}. {_clip(item)}")
        if len(evidence) > MAX_EVIDENCE_LINES:
            lines.append(f"  … 共 {len(evidence)} 条，终端只展示前 {MAX_EVIDENCE_LINES} 条。")
    else:
        lines.append("  （无证据条目；请查看降级提示。）")

    # 降级项（必须显式可见）
    degraded = _degraded_items(candidate, technical)
    if degraded:
        shown = degraded[:3]
        text = "；".join(_clip(item, 60) for item in shown)
        if len(degraded) > len(shown):
            text += f"；…等共 {len(degraded)} 项降级"
        lines.append(_line("降级提示", text))
    else:
        lines.append(_line("降级提示", "无"))

    # 口径与免责（不做建议措辞）
    lines.append(
        _line(
            "口径",
            f"主组 {fmt_text(_get(readings, 'group_label'), fmt_text(_get(readings, 'group_set')))} · N={fmt_num(_get(readings, 'N'))}"
            f" · 规格 {_spec_text(readings)}；仅描述技术状态，不构成投资建议。",
        )
    )

    # 兜底：极端输入（超长证据/降级）不得突破行数上限
    if len(lines) > MAX_TEXT_LINES:
        lines = lines[: MAX_TEXT_LINES - 1] + ["… 摘要过长，已按终端版面截断；详情见 HTML 报告。"]
    return "\n".join(lines).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------
def _direction_text(direction: Any) -> str:
    try:
        return direction_text(int(direction))
    except (TypeError, ValueError):
        return "无方向"


def _cutoff_text(candidate: Any, readings: Dict[str, Any], technical: Any) -> str:
    bars = _get(readings, "bars")
    bars = bars if isinstance(bars, dict) else {}
    for value in (
        _get(bars, "last_date"),
        _get(bars, "as_of"),
        _get(technical, "as_of"),
    ):
        text = fmt_text(value, "")
        if text:
            return text
    return DASH


def _spec_text(readings: Dict[str, Any]) -> str:
    spec_id = fmt_text(_get(readings, "spec_id"), "")
    spec_version = _get(readings, "spec_version")
    if not spec_id and spec_version is None:
        return DASH
    return f"{spec_id or DASH} v{fmt_int(spec_version)}"


def _degraded_items(candidate: Any, technical: Any) -> List[str]:
    items: List[str] = []

    def add(value: Any) -> None:
        text = fmt_text(value, "")
        if text and text not in items:
            items.append(text)

    dimensions = _get(candidate, "dimensions")
    if isinstance(dimensions, dict):
        for dimension_id, dimension in dimensions.items():
            status = getattr(_get(dimension, "status"), "value", _get(dimension, "status"))
            if str(status) != "ok":
                items.append(f"维度「{dimension_id}」状态：{_status_text(_get(dimension, 'status'))}")
            for item in _as_list(_get(dimension, "degraded")):
                add(f"{dimension_id}：{item}")
    for item in _as_list(_get(_get(candidate, "meta"), "degraded")):
        add(f"标的：{item}")
    if not items and technical is not None:
        return []
    return items


def _status_text(status: Any) -> str:
    value = getattr(status, "value", status)
    return {
        "ok": "正常",
        "degraded": "降级",
        "unsupported": "未实现",
        "error": "错误",
    }.get(str(value), fmt_text(status))


__all__ = ["render_text", "MAX_TEXT_LINES", "MAX_EVIDENCE_LINES"]
