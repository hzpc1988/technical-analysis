"""报告层 · 内置段落渲染器（注册到 ``tas.registry.REPORT_SECTIONS``）。

段落清单（与 ``tas/report/API.md`` §3 一一对应）：

=====================  ====================  ==========================================
section_id             标题                  输入 / 内容
=====================  ====================  ==========================================
global.header          —                     标题、标的、截止日、规格、合成数据/降级横幅
global.verdict         结论摘要              综合分/排名、四层方向、共振、段/势力度要点
technical.summary      技术面总览            四层方向/8 类/离差/本段/翻转/力度状态一张表
technical.ma           均线读数              四层 F/M/S、F−S 与 M−S 乖离%、排列
technical.alignment    均线多头条件          甲方 JX：32N/64N/128N/256N 的快/中/慢线持续多头+慢线不降
technical.levels       四级方向与离差        逐层方向、b/c/a、DEV/SUM_DEV/MEAN_DEV、W、动量、valid
technical.strength     力度比较              逐层 power/同向比/反向比/动量/状态/flags + 口径说明
technical.divergence   力度比较 · 背离       甲方公式基准的背离 v2：底（原式）+ 顶（镜像），事件/状态/数值口径可见
technical.segments     最近 8 类区间         每层最近 3 段：区间、标签、根数、涨跌%、均离差、power
technical.evidence     证据与降级            evidence 列表 + degraded 列表（降级必须可见）
global.manifest        运行清单              版本/契约/规格/维度版本/数据源/指纹/降级/备注
global.disclaimer      口径与免责            口径文档路径、技能版本、免责声明
=====================  ====================  ==========================================

扩展约定：新增维度 = 新增 :class:`SectionRenderer` 子类 + :func:`register_section` 注册
（或在第三方包里用 entry point ``tas.report_sections``），本模块与 html 编排无需改动。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..contracts.core import LEVELS, direction_text
from ..version import CONTRACT_VERSION, SKILL_VERSION
from .base import GenericSectionRenderer, SectionContext, SectionRenderer, register_section
from .format import (
    DASH,
    badge,
    dir_chip,
    esc,
    fmt_bool,
    fmt_int,
    fmt_num,
    fmt_pct,
    fmt_ratio,
    fmt_signed,
    fmt_text,
    kv_table,
    table,
)

#: 单标的报告的 technical 默认段落顺序（维度可在 ``meta["report_sections"]`` 覆盖）。
DEFAULT_TECHNICAL_SECTIONS: Tuple[str, ...] = (
    "technical.summary",
    "technical.ma",
    "technical.alignment",
    "technical.levels",
    "technical.strength",
    "technical.divergence",
    "technical.segments",
    "technical.evidence",
)

#: 力度状态 → 颜色语义（A 股习惯：强=红 / 弱=绿）。
_STRONG_STATES = ("极强", "强")
_WEAK_STATES = ("弱", "极弱")


# ---------------------------------------------------------------------------
# 通用取值工具（对 dict / dataclass 都成立；缺失一律 —）
# ---------------------------------------------------------------------------
def _get(obj: Any, key: str, default: Any = None) -> Any:
    """兼容 dict / dataclass / 普通对象的安全取值。"""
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


def _num_or_none(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any, default: str = DASH) -> str:
    if value is None:
        return default
    text = str(value)
    return text if text.strip() else default


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _levels_of(readings: Any) -> Dict[str, Any]:
    return _dict(_get(readings, "levels"))


def _strength_of(readings: Any) -> Dict[str, Any]:
    return _dict(_get(readings, "strength"))


def _strength_levels(strength: Any) -> Dict[str, Any]:
    return _dict(_get(strength, "levels"))


def _segments_of(readings: Any) -> Dict[str, Any]:
    return _dict(_get(readings, "segments"))


def _bars_of(readings: Any) -> Dict[str, Any]:
    return _dict(_get(readings, "bars"))


def _alignment_of(readings: Any) -> Dict[str, Any]:
    return _dict(_get(readings, "alignment"))


def _direction_of(item: Any) -> int:
    try:
        return int(_get(item, "direction", 0))
    except (TypeError, ValueError):
        return 0


def _dir_cell(item: Any) -> str:
    """方向单元格：缺失 → —，否则方向徽章。"""
    if item is None:
        return DASH
    return dir_chip(_direction_of(item))


def _dir_text_of(item: Any) -> str:
    if item is None:
        return DASH
    return direction_text(_direction_of(item))


def _state_badge(item: Any) -> str:
    """力度状态徽章；状态缺失 → —。"""
    if item is None:
        return DASH
    state = _text(_get(item, "state"), DASH)
    if state == DASH:
        return DASH
    kind = "up" if state in _STRONG_STATES else ("down" if state in _WEAK_STATES else "")
    return badge(state, kind)


def _status_text(status: Any) -> str:
    value = getattr(status, "value", status)
    return {
        "ok": "正常",
        "degraded": "降级",
        "unsupported": "未实现",
        "error": "错误",
    }.get(str(value), _text(status))


def _join_text(value: Any, default: str = DASH) -> str:
    """tuple/list → 顿号连接；dict → ``键 值``；空 → —。"""
    if value is None:
        return default
    if isinstance(value, dict):
        if not value:
            return default
        return "、".join(f"{key} {fmt_text(item)}" for key, item in sorted(value.items()))
    if isinstance(value, (list, tuple)):
        items = [fmt_text(item) for item in value]
        return "、".join(items) if items else default
    return fmt_text(value)


def _short(text: Any, limit: int = 16, default: str = DASH) -> str:
    raw = fmt_text(text, default)
    return raw if len(raw) <= limit else raw[:limit] + "…"


def _flip_text(level_reading: Any) -> str:
    flips = _get(level_reading, "flips")
    since = _get(level_reading, "bars_since_flip")
    if flips is None and since is None:
        return DASH
    return f"{fmt_int(flips)} 次 / 距上次 {fmt_int(since)} 根"


def _gap_pct(fast: Any, slow: Any) -> str:
    """(快线 − 慢线) / 慢线 × 100，返回百分比文本；慢线缺失/为 0 → —。"""
    fast_num = _num_or_none(fast)
    slow_num = _num_or_none(slow)
    if fast_num is None or slow_num is None or slow_num == 0:
        return DASH
    return fmt_pct((fast_num - slow_num) / slow_num * 100.0)


def _cutoff_text(ctx: SectionContext) -> str:
    """数据截止日：bars.last_date → bars.as_of → 维度 as_of → 清单 as_of。"""
    readings = ctx.readings if isinstance(ctx.readings, dict) else {}
    bars = _bars_of(readings)
    candidates: List[Any] = []
    screen = ctx.options.get("screen") if isinstance(ctx.options, dict) else None
    if screen is not None:
        candidates.append(_get(screen, "as_of"))
    candidates.extend(
        [
            _get(bars, "last_date"),
            _get(bars, "as_of"),
            _get(ctx.dimension, "as_of"),
            _get(ctx.manifest, "as_of"),
            _get(ctx.candidate, "as_of"),
        ]
    )
    for value in candidates:
        text = fmt_text(value, "")
        if text:
            return text
    return DASH


def _spec_info(ctx: SectionContext) -> Tuple[str, Any]:
    """规格 id / 版本：spec 参数优先，其次运行清单、选股结果、readings 自带。"""
    spec_id = ""
    spec_version: Any = None
    if ctx.spec is not None:
        spec_id = fmt_text(_get(ctx.spec, "spec_id"), "")
        spec_version = _get(ctx.spec, "spec_version")
    manifest = ctx.manifest
    if not spec_id:
        spec_id = fmt_text(_get(manifest, "spec_id"), "")
    if spec_version is None:
        spec_version = _get(manifest, "spec_version")
    screen = ctx.options.get("screen") if isinstance(ctx.options, dict) else None
    if not spec_id:
        spec_id = fmt_text(_get(screen, "spec_id"), "")
    if spec_version is None:
        spec_version = _get(screen, "spec_version")
    readings = ctx.readings if isinstance(ctx.readings, dict) else {}
    if not spec_id:
        spec_id = fmt_text(_get(readings, "spec_id"), "")
    if spec_version is None:
        spec_version = _get(readings, "spec_version")
    return (spec_id or DASH), spec_version


def _spec_text(ctx: SectionContext) -> str:
    spec_id, spec_version = _spec_info(ctx)
    if spec_id == DASH and spec_version is None:
        return DASH
    return f"{spec_id} v{fmt_int(spec_version)}"


def _generated_at(ctx: SectionContext) -> str:
    return fmt_text(ctx.options.get("generated_at") if isinstance(ctx.options, dict) else None)


def _meta_strip(pairs: Sequence[Sequence[Any]]) -> str:
    spans = "".join(
        f'<span class="meta-item"><span class="meta-label">{esc(label)}</span>'
        f'<span class="meta-value">{esc(value)}</span></span>'
        for label, value in pairs
    )
    return f'<div class="rpt-meta">{spans}</div>'


# ---------------------------------------------------------------------------
# global.header
# ---------------------------------------------------------------------------
class HeaderSection(SectionRenderer):
    """页头：标题、标的（或选股样本）、数据截止、生成时间、规格；合成数据与降级横幅。"""

    section_id = "global.header"
    title = ""
    order = 0
    display_name = "报告页头"
    description = "标题、标的/样本、数据核对信息、合成数据与降级横幅。"

    def render(self, ctx: SectionContext) -> str:
        mode = self._mode(ctx)
        parts = [self._render_header(ctx, mode)]
        parts.extend(self._render_banners(ctx, mode))
        return "".join(parts)

    # -- 内部 ---------------------------------------------------------------
    @staticmethod
    def _mode(ctx: SectionContext) -> str:
        options = ctx.options if isinstance(ctx.options, dict) else {}
        mode = options.get("mode")
        if mode:
            return str(mode)
        return "candidate" if ctx.candidate is not None else "screen"

    def _render_header(self, ctx: SectionContext, mode: str) -> str:
        eyebrow = "TAS · 技术面分析与选股"
        if mode == "screen":
            h1 = "技术面选股结果"
            sub = self._screen_sub(ctx)
            meta = self._screen_meta(ctx)
        else:
            h1 = "技术面分析报告"
            sub = self._candidate_sub(ctx.candidate)
            meta = self._candidate_meta(ctx)
        return (
            '<header class="rpt-header">'
            f'<div class="rpt-eyebrow">{esc(eyebrow)}</div>'
            f"<h1>{esc(h1)}</h1>"
            f'<p class="rpt-sub">{esc(sub)}</p>'
            f"{meta}"
            "</header>"
        )

    @staticmethod
    def _candidate_sub(candidate: Any) -> str:
        if candidate is None:
            return f"未提供标的（{DASH}）"
        instrument = _get(candidate, "instrument")
        display = fmt_text(_get(instrument, "display"), "")
        if not display:
            display = fmt_text(_get(instrument, "symbol"), DASH)
        kind = _text(_get(_get(instrument, "kind"), "text"), "")
        market = _text(_get(_get(instrument, "market"), "text"), "")
        extras = " · ".join(part for part in (kind, market) if part)
        return f"{display} · {extras}" if extras else display

    @staticmethod
    def _screen_sub(ctx: SectionContext) -> str:
        screen = ctx.options.get("screen") if isinstance(ctx.options, dict) else None
        spec_text = _spec_text(ctx)
        selected_count = len(_as_list(_get(screen, "selected")))
        universe = _get(screen, "universe_size")
        analyzed = _get(screen, "analyzed")
        pieces = [f"规格 {spec_text}"]
        if universe is not None:
            pieces.append(f"样本 {fmt_int(universe)}")
        if analyzed is not None:
            pieces.append(f"分析 {fmt_int(analyzed)}")
        pieces.append(f"入选 {selected_count}")
        return " · ".join(pieces)

    def _candidate_meta(self, ctx: SectionContext) -> str:
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        group = fmt_text(_get(readings, "group_set"), DASH)
        n_value = fmt_num(_get(readings, "N"))
        return _meta_strip(
            [
                ("数据截止", _cutoff_text(ctx)),
                ("生成时间", _generated_at(ctx)),
                ("规格", _spec_text(ctx)),
                ("均线组", group),
                ("N", n_value),
            ]
        )

    def _screen_meta(self, ctx: SectionContext) -> str:
        return _meta_strip(
            [
                ("数据截止", _cutoff_text(ctx)),
                ("生成时间", _generated_at(ctx)),
                ("规格", _spec_text(ctx)),
                ("标的数", fmt_int(self._screen_count(ctx, "universe_size"))),
                ("入选数", fmt_int(len(_as_list(_get(self._screen(ctx), "selected"))))),
            ]
        )

    @staticmethod
    def _screen(ctx: SectionContext) -> Any:
        return ctx.options.get("screen") if isinstance(ctx.options, dict) else None

    @classmethod
    def _screen_count(cls, ctx: SectionContext, key: str) -> Any:
        return _get(cls._screen(ctx), key)

    # -- 横幅 ---------------------------------------------------------------
    def _render_banners(self, ctx: SectionContext, mode: str) -> List[str]:
        parts: List[str] = []
        synthetic = self._synthetic_text(ctx, mode)
        if synthetic:
            parts.append(
                '<div class="banner banner-synth"><strong>合成数据</strong>：'
                f"{esc(synthetic)}</div>"
            )
        degraded = self._degraded_items(ctx, mode)
        if degraded:
            items = "".join(f"<li>{esc(item)}</li>" for item in degraded)
            parts.append(
                '<div class="degraded-box"><strong>数据降级提示</strong>'
                "<p>以下内容按降级口径展示（样本不足、字段缺失或数据陈旧），结论仅供参考。</p>"
                f"<ul>{items}</ul></div>"
            )
        return parts

    def _synthetic_text(self, ctx: SectionContext, mode: str) -> str:
        if mode == "screen":
            options = ctx.options if isinstance(ctx.options, dict) else {}
            count = options.get("synthetic_count")
            if count is None:
                count = sum(
                    1
                    for cand in _as_list(_get(self._screen(ctx), "selected"))
                    if self._is_synthetic(cand)
                )
            count_num = _num_or_none(count) or 0.0
            if count_num <= 0:
                return ""
            return (
                f"本次选股有 {fmt_int(count_num)} 个标的为合成/演示数据，"
                "仅用于功能验证，不代表真实行情。"
            )
        if self._is_synthetic(ctx.candidate):
            return "本报告基于合成/演示数据生成，仅用于功能验证，不代表真实行情。"
        return ""

    @staticmethod
    def _is_synthetic(candidate: Any) -> bool:
        meta = _get(candidate, "meta")
        return bool(_get(meta, "data_synthetic", False))

    def _degraded_items(self, ctx: SectionContext, mode: str) -> List[str]:
        items: List[str] = []

        def add(text: Any) -> None:
            value = fmt_text(text, "")
            if value and value not in items:
                items.append(value)

        manifest = ctx.manifest
        for item in _as_list(_get(manifest, "degraded")):
            add(f"运行清单：{item}")

        if mode == "screen":
            screen = self._screen(ctx)
            for item in _as_list(_get(screen, "degraded")):
                add(f"选股：{item}")
            degraded_candidates = 0
            for candidate in _as_list(_get(screen, "selected")):
                bad = False
                symbol = fmt_text(_get(_get(candidate, "instrument"), "symbol"), DASH)
                dimensions = _get(candidate, "dimensions", {}) or {}
                if isinstance(dimensions, dict):
                    for dim_id, dimension in dimensions.items():
                        status = getattr(_get(dimension, "status"), "value", _get(dimension, "status"))
                        if str(status) != "ok":
                            add(f"{symbol} · {dim_id} 状态：{_status_text(_get(dimension, 'status'))}")
                            bad = True
                        for item in _as_list(_get(dimension, "degraded"))[:3]:
                            add(f"{symbol} · {dim_id}：{item}")
                            bad = True
                for item in _as_list(_get(_get(candidate, "meta"), "degraded"))[:3]:
                    add(f"{symbol}：{item}")
                    bad = True
                if bad:
                    degraded_candidates += 1
            if degraded_candidates:
                add(f"共 {degraded_candidates} 个入选标的包含降级项（详见各读数卡与 CSV 明细）")
        else:
            candidate = ctx.candidate
            dimensions = _get(candidate, "dimensions", {}) or {}
            if isinstance(dimensions, dict):
                for dim_id, dimension in dimensions.items():
                    status = getattr(_get(dimension, "status"), "value", _get(dimension, "status"))
                    if str(status) != "ok":
                        add(f"维度「{dim_id}」状态：{_status_text(_get(dimension, 'status'))}")
                    for item in _as_list(_get(dimension, "degraded")):
                        add(f"{dim_id}：{item}")
            for item in _as_list(_get(_get(candidate, "meta"), "degraded")):
                add(f"标的：{item}")

        limit = 12
        if len(items) > limit:
            total = len(items)
            items = items[:limit] + [f"…等共 {total} 项降级，详见运行清单与维度证据。"]
        return items


# ---------------------------------------------------------------------------
# global.verdict
# ---------------------------------------------------------------------------
class VerdictSection(SectionRenderer):
    """结论摘要：综合分/排名、四层方向、共振、段/势力度要点、数据截止日。"""

    section_id = "global.verdict"
    title = "结论摘要"
    order = 10
    display_name = "结论摘要"
    description = "综合分、方向共振与力度要点；只描述状态，不含买卖建议。"

    def render(self, ctx: SectionContext) -> str:
        candidate = ctx.candidate
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        strength = _strength_of(readings)
        score = _num_or_none(_get(candidate, "score"))
        rank = _num_or_none(_get(candidate, "rank"))
        alignment = _alignment_of(readings)
        with_shi = _get(strength, "alignment_with_shi")
        if with_shi is None:
            with_shi = _get(alignment, "with_shi")
        rows: List[List[Any]] = []
        # 评分/排名只在选股结果（已排名）里展示；单标的分析不展示自造评分
        if score is not None and rank is not None:
            rows.append(["综合分", fmt_num(score)])
        if rank is not None:
            rows.append(["排名", f"第 {fmt_int(rank)} 名"])
        rows.extend(
            [
                ["共振", _text(_get(strength, "resonance"), "—（无力度读数）")],
                ["与势同向", f"{fmt_int(with_shi)}/4"],
                ["数据截止", _cutoff_text(ctx)],
            ]
        )
        parts: List[str] = [kv_table(rows), self._direction_line(readings), self._strength_line(strength)]
        rejected = _as_list(_get(candidate, "rejected_by"))
        if rejected:
            reason = "、".join(fmt_text(item) for item in rejected)
            parts.append(f'<p class="verdict-line"><span class="verdict-label">否决规则</span>{esc(reason)}</p>')
        parts.append(
            f'<p class="note">{esc("本摘要只描述技术面读数与力度状态，不包含任何买卖建议。")}</p>'
        )
        return "".join(parts)

    @staticmethod
    def _direction_line(readings: Dict[str, Any]) -> str:
        levels = _levels_of(readings)
        if not levels:
            return (
                '<p class="verdict-line"><span class="verdict-label">四层方向</span>'
                f'<span class="dash">{DASH}（无技术面读数）</span></p>'
            )
        chunks = "".join(
            f'<span class="dir-item">{esc(level)}{_dir_cell(_get(levels, level))}</span>'
            for level in LEVELS
        )
        return (
            '<p class="verdict-line"><span class="verdict-label">四层方向</span>'
            f"{chunks}</p>"
        )

    @staticmethod
    def _strength_line(strength: Dict[str, Any]) -> str:
        levels = _strength_levels(strength)
        if not levels:
            return (
                '<p class="verdict-line"><span class="verdict-label">力度要点</span>'
                f'<span class="dash">{DASH}（无力度读数）</span></p>'
            )
        pieces: List[str] = []
        for level in ("段", "势"):
            reading = _get(levels, level)
            if reading is None:
                pieces.append(f"{level}：{DASH}")
                continue
            state = _text(_get(reading, "state"))
            ratio = fmt_ratio(_get(reading, "ratio_prev_same"))
            momentum = _text(_get(reading, "momentum"))
            power = fmt_num(_get(reading, "power"))
            pieces.append(
                f"{level}：状态 {state}、同向力度比 {ratio}、动量 {momentum}、power {power}"
            )
        text = "；".join(pieces) + "。"
        return (
            '<p class="verdict-line"><span class="verdict-label">力度要点</span>'
            f"{esc(text)}</p>"
        )


# ---------------------------------------------------------------------------
# technical.summary
# ---------------------------------------------------------------------------
class TechnicalSummarySection(SectionRenderer):
    """技术面总览：四层方向 / 8 类 / 离差 / 离差和 / 均离差 / 本段 / 翻转 / 力度状态。"""

    section_id = "technical.summary"
    title = "技术面总览"
    order = 20
    display_name = "技术面总览"
    description = "四层方向与离差、本段根数、翻转次数、力度状态一张表。"

    def render(self, ctx: SectionContext) -> str:
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        levels = _levels_of(readings)
        strength_levels = _strength_levels(_strength_of(readings))
        rows: List[List[Any]] = []
        for level in LEVELS:
            level_reading = _get(levels, level)
            strength_reading = _get(strength_levels, level)
            rows.append(
                [
                    level,
                    _dir_cell(level_reading),
                    fmt_text(_get(level_reading, "state")),
                    fmt_num(_get(level_reading, "dev")),
                    fmt_num(_get(level_reading, "sum_dev")),
                    fmt_num(_get(level_reading, "mean_dev")),
                    fmt_int(_get(level_reading, "window")),
                    _flip_text(level_reading),
                    _state_badge(strength_reading),
                ]
            )
        alignment = _alignment_of(readings)
        header_meta = (
            f"均线组 {fmt_text(_get(readings, 'group_set'))} · N={fmt_num(_get(readings, 'N'))}"
            f" · 规格 {_spec_text(ctx)}"
        )
        align_text = (
            f"与势同向 {fmt_int(_get(alignment, 'with_shi'))}/4"
            f" · 全上 {fmt_bool(_get(alignment, 'all_up'))}"
            f" · 全下 {fmt_bool(_get(alignment, 'all_down'))}"
        )
        parts = [
            f'<p class="note">{esc(header_meta)}</p>',
            table(
                ["层级", "方向", "8 类", "DEV", "SUM_DEV", "MEAN_DEV", "本段 W", "翻转", "力度状态"],
                rows,
            ),
            f'<p class="note">{esc(align_text)}</p>',
        ]
        if not levels:
            parts.append(f'<p class="dash">{DASH} 无技术面读数（维度可能未参与分析或数据降级）。</p>')
        return "".join(parts)


# ---------------------------------------------------------------------------
# technical.ma
# ---------------------------------------------------------------------------
class TechnicalMaSection(SectionRenderer):
    """均线读数：四层 F/M/S 数值、F−S 与 M−S 乖离%、排列。"""

    section_id = "technical.ma"
    title = "均线读数"
    order = 30
    display_name = "均线读数"
    description = "四层快/中/慢线数值与乖离、六种排列。"

    def render(self, ctx: SectionContext) -> str:
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        levels = _levels_of(readings)
        rows: List[List[Any]] = []
        for level in LEVELS:
            level_reading = _get(levels, level)
            rows.append(
                [
                    level,
                    fmt_int(_get(level_reading, "p")),
                    fmt_num(_get(level_reading, "f")),
                    fmt_num(_get(level_reading, "m")),
                    fmt_num(_get(level_reading, "s")),
                    _gap_pct(_get(level_reading, "f"), _get(level_reading, "s")),
                    _gap_pct(_get(level_reading, "m"), _get(level_reading, "s")),
                    fmt_text(_get(level_reading, "perm")),
                ]
            )
        parts = [
            table(
                ["层级", "周期 p", "F 快线", "M 中线", "S 慢线", "F−S 乖离%", "M−S 乖离%", "排列"],
                rows,
            ),
            f'<p class="note">{esc("乖离% =（快线或中线 − 慢线）/ 慢线 × 100；排列为 F/M/S 的六种相对位置，相等时显示 —。")}</p>',
        ]
        if not levels:
            parts.append(f'<p class="dash">{DASH} 无均线读数。</p>')
        return "".join(parts)


# ---------------------------------------------------------------------------
# technical.alignment
# ---------------------------------------------------------------------------
class TechnicalAlignmentSection(SectionRenderer):
    """均线多头（JX）条件：逐档是否成立 + 快/中/慢线 + 区间/参考/状态。"""

    section_id = "technical.alignment"
    title = "均线多头条件"
    order = 35
    display_name = "均线多头条件"
    description = "甲方 JX 条件：MA1>MA4、MA2>MA4 持续，且 MA4 不低于中线最后下穿时的慢线值。"

    def render(self, ctx: SectionContext) -> str:
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        alignment = _dict(_get(readings, "ma_alignment"))
        levels = _dict(_get(alignment, "levels"))
        rows: List[List[Any]] = []
        active: List[str] = []
        for name, item in levels.items():
            if not isinstance(item, dict):
                continue
            is_active = bool(item.get("active"))
            if is_active:
                active.append(str(name))
            rows.append(
                [
                    name,
                    fmt_int(item.get("base")),
                    "是" if is_active else "—",
                    fmt_num(item.get("ma1")),
                    fmt_num(item.get("ma2")),
                    fmt_num(item.get("ma4")),
                    fmt_num(item.get("slow_ref")),
                    "是" if bool(item.get("continuous_fast")) else "—",
                    "是" if bool(item.get("continuous_mid")) else "—",
                    fmt_text(item.get("status")),
                ]
            )
        config = _dict(_get(alignment, "config"))
        summary = [
            ["结论", "均线多头：" + ("、".join(active) if active else "无")],
            ["档位", "、".join(str(base) + "N" for base in _as_list(config.get("bases"))) or DASH],
            ["数值口径", f"相对容差 {_text(config.get('rel_eps'))} · 指纹 {_text(config.get('fingerprint'))}"],
            ["公式来源", "甲方 JX 公式；空头为价格镜像扩展（可选，非原式）"],
            ["边界", "只判断均线多头条件；不含价格新高/量能条件，不做买卖建议"],
        ]
        parts: List[str] = [table(
            ["档位", "B", "多头", "MA1", "MA2", "MA4", "慢线参考", "快线持续", "中线持续", "状态"],
            rows,
        ), kv_table(summary)]
        degraded = _as_list(_get(alignment, "degraded"))
        if degraded:
            parts.append(f'<p class="note">{esc("；".join(fmt_text(item) for item in degraded))}</p>')
        parts.append(
            f'<p class="note">{esc("口径：EVERY/BARSLAST 用显式区间状态机实现；相等/NaN 打断区间；无中线下穿事件标 no_cross，不猜。")}</p>'
        )
        return "".join(parts)


# ---------------------------------------------------------------------------
# technical.levels
# ---------------------------------------------------------------------------
class TechnicalLevelsSection(SectionRenderer):
    """四级方向与离差：逐层方向、b/c/a、DEV/SUM_DEV/MEAN_DEV、本段 W、动量、valid。"""

    section_id = "technical.levels"
    title = "四级方向与离差"
    order = 40
    display_name = "四级方向与离差"
    description = "逐层方向判定（b/c）、离差三兄弟、本段根数与有效标记。"

    def render(self, ctx: SectionContext) -> str:
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        levels = _levels_of(readings)
        rows: List[List[Any]] = []
        for level in LEVELS:
            level_reading = _get(levels, level)
            rows.append(
                [
                    level,
                    _dir_cell(level_reading),
                    fmt_signed(_get(level_reading, "b")),
                    fmt_signed(_get(level_reading, "c")),
                    fmt_signed(_get(level_reading, "a")),
                    fmt_num(_get(level_reading, "dev")),
                    fmt_num(_get(level_reading, "sum_dev")),
                    fmt_num(_get(level_reading, "mean_dev")),
                    fmt_int(_get(level_reading, "window")),
                    fmt_text(_get(level_reading, "momentum")),
                    fmt_bool(_get(level_reading, "valid")),
                ]
            )
        parts = [
            table(
                ["层级", "方向", "b", "c", "a", "DEV", "SUM_DEV", "MEAN_DEV", "本段 W", "动量", "valid"],
                rows,
            ),
            f'<p class="note">{esc("b=F−S 符号，c=M−S 符号（方向只由 b、c 定）；a=F−M 符号只描述快线相对中线；valid 表示方向已定。")}</p>',
        ]
        if not levels:
            parts.append(f'<p class="dash">{DASH} 无逐层读数。</p>')
        return "".join(parts)


# ---------------------------------------------------------------------------
# technical.strength
# ---------------------------------------------------------------------------
class TechnicalStrengthSection(SectionRenderer):
    """力度比较：逐层 power、同向/反向力度比、动量、状态、flags + 口径说明。"""

    section_id = "technical.strength"
    title = "力度比较"
    order = 50
    display_name = "力度比较"
    description = "当前段力度与前一同比/反向段的比值，状态分档与阈值口径。"

    def render(self, ctx: SectionContext) -> str:
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        strength = _strength_of(readings)
        strength_levels = _strength_levels(strength)
        rows: List[List[Any]] = []
        for level in LEVELS:
            reading = _get(strength_levels, level)
            flags = _as_list(_get(reading, "flags"))
            rows.append(
                [
                    level,
                    _dir_cell(reading),
                    fmt_num(_get(reading, "power")),
                    fmt_num(_get(reading, "power_prev_same")),
                    fmt_ratio(_get(reading, "ratio_prev_same")),
                    fmt_num(_get(reading, "power_prev_opposite")),
                    fmt_ratio(_get(reading, "ratio_prev_opposite")),
                    fmt_text(_get(reading, "momentum")),
                    _state_badge(reading),
                    "、".join(fmt_text(flag) for flag in flags) if flags else DASH,
                ]
            )
        summary = [
            ["共振", _text(_get(strength, "resonance"))],
            ["共振方向", dir_chip(_get(strength, "resonance_dir", 0))],
            ["与势同向", f"{fmt_int(_get(strength, 'alignment_with_shi'))}/4"],
            ["力度综合分", fmt_num(_get(strength, "composite"))],
            ["力度规格版本", fmt_text(_get(strength, "spec_version"))],
            ["备注", _join_text(_get(strength, "notes"))],
        ]
        parts: List[str] = [
            table(
                ["层级", "方向", "power", "前同向 power", "同向比", "前反向 power", "反向比", "动量", "状态", "标记"],
                rows,
            ),
            kv_table(summary),
            f'<p class="note">{esc(self._caliber_text(ctx))}</p>',
        ]
        if not strength_levels:
            parts.append(f'<p class="dash">{DASH} 无力度读数（力度规格未接入或数据降级）。</p>')
        return "".join(parts)

    @staticmethod
    def _caliber_text(ctx: SectionContext) -> str:
        """口径说明一句；阈值若能从传入 spec 读到就写具体值（值来自 spec，不硬编码）。"""
        params = _get(ctx.spec, "params")
        if isinstance(params, dict):
            thresholds = {key: _num_or_none(params.get(key)) for key in (
                "very_weak_ratio",
                "weak_ratio",
                "strong_ratio",
                "very_strong_ratio",
            )}
            if any(value is not None for value in thresholds.values()):
                spec_version = fmt_text(_get(ctx.spec, "spec_id"), "")
                version_part = f"（{spec_version} v{fmt_int(_get(ctx.spec, 'spec_version'))}）" if spec_version else ""
                pieces = []
                mapping = (
                    ("very_weak_ratio", "极弱<"),
                    ("weak_ratio", "弱<"),
                    ("strong_ratio", "强≥"),
                    ("very_strong_ratio", "极强≥"),
                )
                for key, label in mapping:
                    value = thresholds.get(key)
                    if value is not None:
                        pieces.append(f"{label} {fmt_ratio(value)}")
                return (
                    "口径：段力度 = |均离差| / |S(段末)|；state 按同向力度比分档，"
                    f"阈值 {' / '.join(pieces)}{version_part}，为基线占位参数。"
                )
        return (
            "口径：段力度 = |均离差| / |S(段末)|；ratio_prev_same = 当前段 / 上一同向段，"
            "state 按该比值分档。阈值见 spec/strength/default.json（基线占位，待甲方迭代）；"
            "力度读数只描述技术状态。"
        )


# ---------------------------------------------------------------------------
# technical.divergence
# ---------------------------------------------------------------------------
class TechnicalDivergenceSection(SectionRenderer):
    """力度比较 · 背离：甲方公式（底）+ 镜像对称扩展（顶），档位与状态可见。"""

    section_id = "technical.divergence"
    title = "力度比较 · 背离"
    order = 55
    display_name = "力度比较 · 背离"
    description = "以甲方通达信公式为基准的背离判断：补偿求和、NaN 掩码、双方向与事件状态。"

    def render(self, ctx: SectionContext) -> str:
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        divergences = _dict(_get(readings, "divergences"))
        levels = _dict(_get(divergences, "levels"))
        rows: List[List[Any]] = []
        bottom: List[str] = []
        top: List[str] = []
        for name, item in levels.items():
            if not isinstance(item, dict):
                continue
            direction_name = str(item.get("direction") or "")
            is_active = bool(item.get("active"))
            if is_active:
                (bottom if direction_name == "bottom" else top).append(str(name))
            rows.append(
                [
                    name,
                    "底" if direction_name == "bottom" else "顶",
                    f"{_text(item.get('child_group'))} → {_text(item.get('parent_group'))}",
                    "是" if is_active else "—",
                    fmt_num(item.get("child_sum_dev")),
                    fmt_num(item.get("prior_extreme")),
                    fmt_int(item.get("bars_since_parent_extreme")),
                    fmt_text(item.get("status")),
                    "是" if bool(item.get("reference_dev_active")) else "—",
                ]
            )
        config = _dict(_get(divergences, "config"))
        summary_payload = _dict(_get(readings, "divergence_summary"))
        summary = [
            ["结论", f"底背离 {'、'.join(bottom) if bottom else '无'}；顶背离 {'、'.join(top) if top else '无'}"],
            ["组合描述", f"命中 {_text(summary_payload.get('active_count'))} 档（底 {_text(summary_payload.get('bottom_count'))} / 顶 {_text(summary_payload.get('top_count'))}）；方向状态 {_text(summary_payload.get('direction_state'))}"],
            ["公式来源", "底背离 = 甲方通达信原式；顶背离 = 镜像对称扩展（已标注，非原式）"],
            ["数值口径", f"{_text(config.get('numerical'))} · 比较 {_text(config.get('compare'))} · 指纹 {_text(config.get('fingerprint'))}"],
            ["变量映射", "XXX=方向（±2↔±1）· SUM_DEV=区段离差和 · MA1=快线 F"],
            ["DEV 条件", "原公式注释掉的条件仅作只读参考（最后一列），不参与主判断"],
        ]
        parts: List[str] = [table(
            ["档位", "方向", "子层 → 父层", "背离", "子层离差和", "前极值", "距父层极值(根)", "状态", "DEV 参考"],
            rows,
        ), kv_table(summary)]
        if not rows:
            parts.append(f'<p class="dash">{DASH} 无背离读数（数据降级或样本不足）。</p>')
        else:
            degraded = _as_list(_get(divergences, "degraded"))
            if degraded:
                parts.append(f'<p class="note">{esc("；".join(fmt_text(item) for item in degraded))}</p>')
            parts.append(
                f'<p class="note">{esc("口径：以甲方公式为基准，区段离差和用补偿求和、无效值用掩码比较；顶背离为镜像扩展；不做买卖建议。")}</p>'
            )
        return "".join(parts)


# ---------------------------------------------------------------------------
# technical.segments
# ---------------------------------------------------------------------------
class TechnicalSegmentsSection(SectionRenderer):
    """最近 8 类区间：每层最近 3 段（区间日期、标签、根数、涨跌%、均离差、power）。"""

    section_id = "technical.segments"
    title = "最近 8 类区间"
    order = 60
    display_name = "最近 8 类区间"
    description = "逐层最近 3 个 8 类段（同标签连续区间）的区间、涨跌、均离差与力度。"

    def render(self, ctx: SectionContext) -> str:
        readings = ctx.readings if isinstance(ctx.readings, dict) else {}
        segments = _segments_of(readings)
        parts: List[str] = []
        if not segments:
            return f'<p class="dash">{DASH} 无区间（8 类段）数据。</p>'
        for level in LEVELS:
            level_segments = _as_list(_get(segments, level))[-3:]
            parts.append(f"<h3>{esc(level)} · 最近 {len(level_segments)} 段</h3>")
            if not level_segments:
                parts.append(f'<p class="dash">{DASH} 该层无区间数据。</p>')
                continue
            rows: List[List[Any]] = []
            for segment in level_segments:
                rel = _num_or_none(_get(segment, "mean_dev_rel"))
                power = fmt_num(abs(rel)) if rel is not None else DASH
                rows.append(
                    [
                        f"{fmt_text(_get(segment, 'start_date'), DASH)} ~ {fmt_text(_get(segment, 'end_date'), DASH)}",
                        fmt_text(_get(segment, "label")),
                        fmt_int(_get(segment, "bars")),
                        fmt_pct(_get(segment, "change_pct")),
                        fmt_num(_get(segment, "mean_dev")),
                        power,
                        fmt_bool(_get(segment, "is_current")),
                    ]
                )
            parts.append(
                table(["区间日期", "标签", "根数", "涨跌%", "均离差", "power", "当前"], rows)
            )
        parts.append(
            f'<p class="note">{esc("power = |mean_dev_rel| = |均离差| / |S(段末)|；最新段在每张表的最后一行。")}</p>'
        )
        return "".join(parts)


# ---------------------------------------------------------------------------
# technical.evidence
# ---------------------------------------------------------------------------
class TechnicalEvidenceSection(SectionRenderer):
    """证据与降级：evidence 列表 + degraded 列表（降级必须可见）。"""

    section_id = "technical.evidence"
    title = "证据与降级"
    order = 70
    display_name = "证据与降级"
    description = "维度证据条目与降级项，降级不隐藏。"

    def render(self, ctx: SectionContext) -> str:
        dimension = ctx.dimension if ctx.dimension is not None else self._fallback_dimension(ctx)
        if dimension is None:
            return (
                '<div class="degraded-box"><strong>维度结果缺失</strong>：'
                f"{esc('未拿到技术面维度结果，证据与降级项无法展示（报告其余段落继续渲染）。')}</div>"
            )
        status = _get(dimension, "status")
        rows = [
            ["维度", fmt_text(_get(dimension, "dimension"))],
            ["版本", fmt_text(_get(dimension, "version"))],
            ["状态", _status_text(status)],
            ["数据截止", fmt_text(_get(dimension, "as_of"))],
            ["评分", fmt_num(_get(dimension, "score"))],
            ["信号数", fmt_int(len(_as_list(_get(dimension, "signals"))))],
        ]
        parts: List[str] = [kv_table(rows), "<h3>证据</h3>"]
        evidence = [fmt_text(item, "") for item in _as_list(_get(dimension, "evidence"))]
        evidence = [item for item in evidence if item]
        if evidence:
            items = "".join(f"<li>{esc(item)}</li>" for item in evidence)
            parts.append(f'<ul class="evidence">{items}</ul>')
        else:
            parts.append(f'<p class="dash">{DASH} 无证据条目（缺少证据不代表分析正常，请查看降级项）。</p>')

        degraded = [fmt_text(item, "") for item in _as_list(_get(dimension, "degraded"))]
        degraded = [item for item in degraded if item]
        parts.append("<h3>降级项</h3>")
        if degraded:
            items = "".join(f"<li>{esc(item)}</li>" for item in degraded)
            parts.append(
                '<div class="degraded-box"><strong>数据降级提示</strong>'
                f'<p>以下降级项已按降级口径展示，未参与或仅部分参与评分：</p><ul>{items}</ul></div>'
            )
        else:
            parts.append(f'<p class="note">{esc("本维度无降级项。")}</p>')
        return "".join(parts)

    @staticmethod
    def _fallback_dimension(ctx: SectionContext) -> Any:
        candidate = ctx.candidate
        dimensions = _get(candidate, "dimensions", {}) or {}
        if not isinstance(dimensions, dict):
            return None
        return dimensions.get("technical") or next(iter(dimensions.values()), None)


# ---------------------------------------------------------------------------
# global.manifest
# ---------------------------------------------------------------------------
class ManifestSection(SectionRenderer):
    """运行清单：版本、契约、规格、维度版本、数据源、指纹、降级、备注。"""

    section_id = "global.manifest"
    title = "运行清单"
    order = 80
    display_name = "运行清单"
    description = "回答“什么版本、什么数据、什么规格、哪几段降级”。"

    def render(self, ctx: SectionContext) -> str:
        manifest = ctx.manifest
        if manifest is None:
            return (
                f'<p class="dash">{DASH} 未提供运行清单（manifest=None）：版本、数据来源与降级项无法追溯。</p>'
            )
        rows = [
            ["运行 id", _text(_get(manifest, "run_id"))],
            ["开始时间", _text(_get(manifest, "started_at"))],
            ["结束时间", _text(_get(manifest, "finished_at"))],
            ["数据截止", _text(_get(manifest, "as_of"))],
            ["技能版本", _text(_get(manifest, "skill_version"))],
            ["契约版本", fmt_int(_get(manifest, "contract_version"))],
            ["规格", self._spec_row(ctx, manifest)],
            ["维度版本", _join_text(_get(manifest, "dimension_versions"))],
            ["因子版本", _join_text(_get(manifest, "factor_versions"))],
            ["规则版本", _join_text(_get(manifest, "rule_versions"))],
            ["数据能力", _join_text(_get(manifest, "capabilities_used"))],
            ["数据源", _join_text(_get(manifest, "data_sources"))],
            ["代码指纹", _short(_get(manifest, "code_fingerprint"))],
            ["数据指纹", _short(_get(manifest, "data_fingerprint"))],
            ["备注", _join_text(_get(manifest, "notes"))],
        ]
        parts: List[str] = [kv_table(rows)]
        degraded = [fmt_text(item, "") for item in _as_list(_get(manifest, "degraded"))]
        degraded = [item for item in degraded if item]
        if degraded:
            items = "".join(f"<li>{esc(item)}</li>" for item in degraded)
            parts.append(
                '<div class="degraded-box"><strong>运行降级项</strong>'
                f"<ul>{items}</ul></div>"
            )
        return "".join(parts)

    @staticmethod
    def _spec_row(ctx: SectionContext, manifest: Any) -> str:
        spec_id = fmt_text(_get(manifest, "spec_id"), "")
        spec_version = _get(manifest, "spec_version")
        if not spec_id:
            spec_id, spec_version = _spec_info(ctx)
        if spec_id == DASH and spec_version is None:
            return DASH
        return f"{spec_id} v{fmt_int(spec_version)}"


# ---------------------------------------------------------------------------
# global.disclaimer
# ---------------------------------------------------------------------------
class DisclaimerSection(SectionRenderer):
    """口径与免责：口径文档路径、技能版本、免责声明。"""

    section_id = "global.disclaimer"
    title = "口径与免责"
    order = 90
    display_name = "口径与免责"
    description = "口径文档、技能版本与免责声明（不构成投资建议）。"

    #: 口径文档相对仓库根的路径（以文本呈现，不生成外部链接）。
    CALIBER_DOCS: Tuple[str, ...] = (
        "定义/分型笔段势-均线组-方向-力度.md",
        "spec/technical/default.json",
        "spec/strength/default.json",
    )

    def render(self, ctx: SectionContext) -> str:
        docs = "；".join(self.CALIBER_DOCS)
        rows = [
            ["口径文档", docs],
            ["技能版本", f"TAS {SKILL_VERSION}（契约 v{CONTRACT_VERSION}）"],
            ["报告生成方式", "报告层按可注册段落拼装；固定输入与生成时间下字节可复现。"],
        ]
        return "".join(
            [
                kv_table(rows),
                f'<p class="note">{esc("本报告只做技术面指标计算、读数展示与截面排序，不构成任何投资建议；据此操作，风险自负。")}</p>',
                f'<p class="note">{esc("数据结构与字段口径见运行清单中的契约版本；降级项在各段落与清单中显式标注。")}</p>',
            ]
        )


# ---------------------------------------------------------------------------
# 注册入口
# ---------------------------------------------------------------------------
BUILTIN_SECTION_RENDERERS: Tuple[SectionRenderer, ...] = (
    HeaderSection(),
    VerdictSection(),
    TechnicalSummarySection(),
    TechnicalMaSection(),
    TechnicalAlignmentSection(),
    TechnicalLevelsSection(),
    TechnicalStrengthSection(),
    TechnicalDivergenceSection(),
    TechnicalSegmentsSection(),
    TechnicalEvidenceSection(),
    ManifestSection(),
    DisclaimerSection(),
)


def builtin_section_ids() -> List[str]:
    """内置段落 id 列表（注册顺序 = 推荐展示顺序）。"""
    return [renderer.section_id for renderer in BUILTIN_SECTION_RENDERERS]


def register_builtin_sections(registry: Any = None) -> List[str]:
    """幂等注册内置段落 + 通用兜底渲染器；返回本次真正新增的 section_id。

    由 bootstrap（技能启动）调用；``render_report`` 也会调用一次以自保。
    已注册的段落直接跳过，不会抛重复注册错误。
    """
    added: List[str] = []
    for renderer in (*BUILTIN_SECTION_RENDERERS, GenericSectionRenderer()):
        if register_section(renderer, registry=registry):
            added.append(renderer.section_id)
    return added


__all__ = [
    "DEFAULT_TECHNICAL_SECTIONS",
    "BUILTIN_SECTION_RENDERERS",
    "HeaderSection",
    "VerdictSection",
    "TechnicalSummarySection",
    "TechnicalMaSection",
    "TechnicalAlignmentSection",
    "TechnicalLevelsSection",
    "TechnicalStrengthSection",
    "TechnicalDivergenceSection",
    "TechnicalSegmentsSection",
    "TechnicalEvidenceSection",
    "ManifestSection",
    "DisclaimerSection",
    "builtin_section_ids",
    "register_builtin_sections",
]
