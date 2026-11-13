"""报告层 · 单文件 HTML 报告编排。

两条产物形态（见 ``tas/report/API.md`` §5）：

- **单标的**（:class:`Candidate`）：页头 → 结论摘要 → ``technical.*`` 段落 → 运行清单 → 口径免责；
- **选股结果**（:class:`ScreenResult` 或 ``list[Candidate]``）：页头（规格/样本数）→ 选中清单表 →
  前 10 个紧凑读数卡 → CSV 明细路径提示 → 运行清单 → 口径免责。

版面硬约束：

- 单文件：``<meta charset="utf-8">`` + 内联 ``<style>``，**没有任何 http(s) 外部资源引用**，双击即开；
- 表格外层 ``.table-wrap`` 可横向滚动，窄屏可用；
- 确定性：相同输入 + 固定 ``generated_at`` → 两次生成字节一致；
- 数字格式统一走 :mod:`tas.report.format`（NaN/None → —）；
- 报告的核心是“拼段落”：:func:`render_section` 按 section_id 找注册渲染器，未注册走通用兜底，
  单个段落异常只降级该段，绝不整页报错。
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

from ..contracts.results import Candidate, DimensionResult, RunManifest, ScreenResult
from ..version import CONTRACT_VERSION, SKILL_VERSION
from .base import SectionContext, render_section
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
    fmt_text,
    table,
)
from .sections import DEFAULT_TECHNICAL_SECTIONS, register_builtin_sections

#: 页面标题里的日期（取生成时间的日期部分；缺省时取当天）。
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

#: 选股结果中展开读数卡的标的数量上限；其余给 CSV 路径提示。
MAX_COMPACT_CARDS = 10

#: 单标的报告体积上限（API.md §5：< 300KB）。
MAX_SINGLE_REPORT_BYTES = 300 * 1024

#: 内联样式：单文件、无外部资源、可打印。颜色只在这里定义，正文不内联颜色。
_CSS = """
:root{
  --ink:#1f2933;--muted:#697586;--line:#d7dde5;--bg:#f4f6f8;--card:#ffffff;
  --up:#b42318;--up-bg:#fef3f2;--down:#067647;--down-bg:#ecfdf3;
  --flat:#697586;--flat-bg:#f2f4f7;--warn:#b54708;--warn-bg:#fffaeb;
  --err:#912018;--err-bg:#fef3f2;--accent:#1d4ed8;
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{background:var(--bg);color:var(--ink);
  font:14px/1.65 system-ui,-apple-system,"Segoe UI","Microsoft YaHei","PingFang SC",sans-serif;
  -webkit-font-smoothing:antialiased}
.rpt-page{max-width:1200px;margin:0 auto;padding:28px 20px 56px}
.rpt-header{border-bottom:3px solid var(--ink);padding-bottom:14px;margin-bottom:6px}
.rpt-eyebrow{font-size:12px;letter-spacing:.16em;color:var(--muted)}
.rpt-header h1{margin:6px 0 4px;font-size:26px;line-height:1.3}
.rpt-sub{margin:0 0 10px;font-size:15px;color:var(--ink)}
.rpt-meta{display:flex;flex-wrap:wrap;gap:8px 22px;border-top:1px solid var(--line);padding-top:10px}
.meta-item{display:inline-flex;gap:6px;align-items:baseline;font-size:12px}
.meta-label{color:var(--muted)}
.meta-value{font-weight:600;font-variant-numeric:tabular-nums}
.sec{margin:22px 0 0;padding:0 0 4px}
.sec h2{margin:0 0 10px;font-size:17px;padding-bottom:6px;border-bottom:1px solid var(--line)}
.sec h3{margin:16px 0 6px;font-size:14px}
.banner{border-radius:6px;padding:10px 12px;margin:14px 0 0;font-size:13px;border:1px solid}
.banner-synth{background:var(--warn-bg);border-color:#f6d08a;color:var(--warn)}
.degraded-box{background:var(--err-bg);border:1px solid #f2b8b5;border-radius:6px;
  padding:10px 12px;margin:12px 0 0;font-size:13px;color:var(--err)}
.degraded-box p{margin:4px 0}
.degraded-box ul{margin:4px 0 0;padding-left:20px}
.degraded-box li{margin:2px 0}
.table-wrap{overflow-x:auto;margin:8px 0 10px;border:1px solid var(--line);border-radius:6px;background:var(--card)}
table.tbl{width:100%;border-collapse:collapse;font-size:13px;min-width:520px}
table.tbl th,table.tbl td{padding:6px 10px;border-bottom:1px solid var(--line);
  text-align:left;vertical-align:top;white-space:nowrap}
table.tbl th{background:#eef1f5;font-weight:600}
table.tbl tbody tr:last-child td{border-bottom:0}
table.tbl tbody tr:nth-child(even) td{background:#fafbfc}
table.tbl-kv{min-width:320px}
table.tbl-kv td:first-child{width:150px;color:var(--muted)}
table.tbl-kv td:last-child{white-space:normal}
.chip{display:inline-block;padding:0 8px;border-radius:10px;font-size:12px;font-weight:600;line-height:20px}
.chip.up{background:var(--up-bg);color:var(--up)}
.chip.down{background:var(--down-bg);color:var(--down)}
.chip.flat{background:var(--flat-bg);color:var(--flat)}
.badge{display:inline-block;padding:0 7px;border-radius:4px;font-size:12px;line-height:19px;
  border:1px solid var(--line);background:#fff}
.badge-up{background:var(--up-bg);border-color:#f2b8b5;color:var(--up)}
.badge-down{background:var(--down-bg);border-color:#a6e3bd;color:var(--down)}
.note{color:var(--muted);font-size:12px;margin:6px 0}
.dash{color:var(--muted)}
.evidence{margin:6px 0;padding-left:20px}
.evidence li{margin:3px 0}
.verdict-line{margin:8px 0;font-size:13px}
.verdict-label{display:inline-block;min-width:76px;color:var(--muted);margin-right:8px}
.dir-item{display:inline-flex;gap:4px;align-items:center;margin-right:14px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(430px,1fr));gap:14px;margin:10px 0}
.rpt-card{border:1px solid var(--line);border-radius:8px;background:var(--card);padding:12px 14px}
.card-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:10px;
  border-bottom:1px solid var(--line);padding-bottom:8px;margin-bottom:8px}
.card-rank{font-weight:700;color:var(--accent);font-size:15px}
.card-name{font-weight:700;font-size:15px}
.card-score{margin-left:auto;font-weight:700;font-variant-numeric:tabular-nums}
.card-line{margin:5px 0;font-size:12.5px}
.card-line .label{color:var(--muted);margin-right:6px}
.cards .table-wrap{margin:6px 0 0;border:0;background:transparent}
.cards table.tbl{min-width:0}
.cards table.tbl th,.cards table.tbl td{padding:4px 7px;white-space:normal;font-size:12px}
.rpt-foot{margin-top:36px;border-top:1px solid var(--line);padding-top:12px;
  font-size:12px;color:var(--muted);text-align:center}
code{background:#eef1f5;border-radius:3px;padding:0 4px;font-size:12px}
@media (max-width:640px){
  .rpt-page{padding:18px 12px 40px}
  .rpt-header h1{font-size:21px}
  .cards{grid-template-columns:1fr}
}
@media print{
  body{background:#fff}
  .table-wrap{overflow:visible;border:0}
  table.tbl{min-width:0}
  .rpt-card{break-inside:avoid}
}
""".strip()


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------
def render_report(
    items: Any,
    out_path: str | Path,
    *,
    manifest: Optional[RunManifest] = None,
    spec: Any = None,
    title: str = "",
    generated_at: Optional[str] = None,
    csv_path: Optional[str] = None,
) -> Path:
    """生成单文件 HTML 报告并落盘，返回报告路径。

    参数
    ----
    items:
        :class:`Candidate`（单标的）、:class:`ScreenResult`（选股结果）
        或 ``Sequence[Candidate]``（按选股结果形态渲染）。
    out_path: 输出 HTML 路径（父目录自动创建）。
    manifest: 运行清单；选股结果未显式传入时使用 ``ScreenResult.manifest``。
    spec: 规格对象或 JSON dict（读 ``spec_id`` / ``spec_version`` / ``params``）。
    title: 页面标题；空串时自动生成（含技能名与日期）。
    generated_at: 生成时间字符串；固定它可让输出字节可复现。
    csv_path: 选股结果的 CSV 明细路径（提示用）；缺省时从清单备注里找 ``*.csv``。
    """
    register_builtin_sections()  # 幂等：即使 bootstrap 未调用也不会整页走兜底

    mode, screen, candidate = _normalise(items, manifest, spec)
    generated = generated_at or dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    page_title = _compose_page_title(title, mode, candidate, screen, generated)
    effective_manifest = manifest
    if effective_manifest is None and screen is not None:
        effective_manifest = _get(screen, "manifest")

    if mode == "candidate" and candidate is not None:
        body = _render_candidate_body(candidate, effective_manifest, spec, generated, page_title)
    else:
        body = _render_screen_body(
            screen, effective_manifest, spec, generated, page_title, csv_path
        )
    document = _assemble(page_title, body, generated)

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document, encoding="utf-8", newline="\n")
    return target


# ---------------------------------------------------------------------------
# 输入归一化
# ---------------------------------------------------------------------------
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


def _normalise(
    items: Any, manifest: Optional[RunManifest], spec: Any
) -> Tuple[str, Optional[ScreenResult], Optional[Candidate]]:
    """把三种入参统一成 (mode, ScreenResult, Candidate)。"""
    if isinstance(items, ScreenResult):
        return "screen", items, None
    if isinstance(items, Candidate):
        return "candidate", None, items
    if isinstance(items, (str, bytes)) or items is None:
        raise TypeError(
            "render_report 的 items 必须是 Candidate、ScreenResult 或 Sequence[Candidate]；"
            f"收到 {type(items).__name__}"
        )
    try:
        collected = list(items)
    except TypeError as exc:
        raise TypeError(
            "render_report 的 items 必须是 Candidate、ScreenResult 或 Sequence[Candidate]；"
            f"收到 {type(items).__name__}"
        ) from exc
    for item in collected:
        if not isinstance(item, Candidate):
            raise TypeError(
                "items 序列只能包含 Candidate；"
                f"第 {collected.index(item)} 项是 {type(item).__name__}"
            )
    return "screen", _screen_from_candidates(collected, manifest, spec), None


def _screen_from_candidates(
    candidates: Sequence[Candidate],
    manifest: Optional[RunManifest],
    spec: Any,
) -> ScreenResult:
    """把候选列表包装成一次“选股结果”，使 list 入参与 ScreenResult 同构渲染。"""
    spec_id = fmt_text(_get(spec, "spec_id"), "") or fmt_text(_get(manifest, "spec_id"), "")
    spec_version = _get(spec, "spec_version")
    if spec_version is None:
        spec_version = _get(manifest, "spec_version")
    if spec_version is None:
        spec_version = 0
    as_of = fmt_text(_get(manifest, "as_of"), "")
    if not as_of:
        for candidate in candidates:
            as_of = _candidate_as_of(candidate)
            if as_of:
                break
    return ScreenResult(
        spec_id=str(spec_id),
        spec_version=int(spec_version or 0),
        as_of=as_of,
        universe_size=len(candidates),
        analyzed=len(candidates),
        selected=list(candidates),
        rejected=[],
        degraded=[],
        manifest=manifest,
    )


def _candidate_as_of(candidate: Any) -> str:
    technical = _technical_dimension(candidate)
    readings = _get(technical, "readings")
    if isinstance(readings, dict):
        bars = _get(readings, "bars")
        for value in (_get(bars, "last_date"), _get(bars, "as_of")):
            text = fmt_text(value, "")
            if text:
                return text
    return fmt_text(_get(technical, "as_of"), "")


# ---------------------------------------------------------------------------
# 单标的报告
# ---------------------------------------------------------------------------
def _technical_dimension(candidate: Any) -> Optional[DimensionResult]:
    dimensions = _get(candidate, "dimensions")
    if isinstance(dimensions, dict):
        dimension = dimensions.get("technical")
        if dimension is not None:
            return dimension
    return None


def _dimension_for_section(candidate: Any, section_id: str, technical: Any) -> Any:
    """段落 ↔ 维度：``technical.*`` 用技术面维度，``global.*`` 用主维度，其它按前缀找。"""
    prefix = section_id.split(".", 1)[0]
    if prefix == "global":
        return technical
    dimensions = _get(candidate, "dimensions")
    if isinstance(dimensions, dict) and prefix in dimensions:
        return dimensions[prefix]
    return technical


def _dimension_section_ids(candidate: Any, dimension_id: str, fallback: Sequence[str]) -> List[str]:
    """维度声明的 ``meta["report_sections"]`` 优先，否则用该维度的默认段落。"""
    dimension = None
    dimensions = _get(candidate, "dimensions")
    if isinstance(dimensions, dict):
        dimension = dimensions.get(dimension_id)
    declared = _get(_get(dimension, "meta"), "report_sections")
    if isinstance(declared, (list, tuple)):
        declared_ids = [str(section_id) for section_id in declared if str(section_id).strip()]
        if declared_ids:
            return declared_ids
    return list(fallback)


def _candidate_section_ids(candidate: Any) -> List[str]:
    """单标的页面段落顺序：页头 → 结论 → technical.* → 其它维度段落 → 清单 → 免责。"""
    ordered: List[str] = ["global.header", "global.verdict"]
    ordered.extend(_dimension_section_ids(candidate, "technical", DEFAULT_TECHNICAL_SECTIONS))
    dimensions = _get(candidate, "dimensions")
    if isinstance(dimensions, dict):
        for dimension_id in dimensions:
            if dimension_id == "technical":
                continue
            ordered.extend(
                _dimension_section_ids(candidate, dimension_id, (f"{dimension_id}.summary",))
            )
    ordered.extend(["global.manifest", "global.disclaimer"])
    deduplicated: List[str] = []
    for section_id in ordered:
        if section_id not in deduplicated:
            deduplicated.append(section_id)
    return deduplicated


def _render_candidate_body(
    candidate: Candidate,
    manifest: Optional[RunManifest],
    spec: Any,
    generated_at: str,
    page_title: str,
) -> List[str]:
    technical = _technical_dimension(candidate)
    readings = _get(technical, "readings")
    readings = readings if isinstance(readings, dict) else {}
    options = {
        "mode": "candidate",
        "generated_at": generated_at,
        "page_title": page_title,
    }
    parts: List[str] = []
    for section_id in _candidate_section_ids(candidate):
        dimension = _dimension_for_section(candidate, section_id, technical)
        ctx = SectionContext(
            section_id=section_id,
            candidate=candidate,
            dimension=dimension,
            readings=readings,
            manifest=manifest,
            spec=spec,
            options=options,
        )
        parts.append(render_section(ctx))
    return parts


# ---------------------------------------------------------------------------
# 选股结果报告
# ---------------------------------------------------------------------------
def _render_screen_body(
    screen: Optional[ScreenResult],
    manifest: Optional[RunManifest],
    spec: Any,
    generated_at: str,
    page_title: str,
    csv_path: Optional[str],
) -> List[str]:
    selected = _as_list(_get(screen, "selected"))
    synthetic_count = sum(1 for candidate in selected if _is_synthetic(candidate))
    options = {
        "mode": "screen",
        "generated_at": generated_at,
        "page_title": page_title,
        "screen": screen,
        "synthetic_count": synthetic_count,
        "csv_path": csv_path,
    }
    parts: List[str] = [
        render_section(
            SectionContext(
                section_id="global.header",
                candidate=None,
                dimension=None,
                readings={},
                manifest=manifest,
                spec=spec,
                options=options,
            )
        ),
        _render_selection_table(screen, selected),
        _render_compact_cards(selected[: MAX_COMPACT_CARDS]),
        _render_csv_section(screen, selected, manifest, csv_path),
        render_section(
            SectionContext(
                section_id="global.manifest",
                candidate=None,
                dimension=None,
                readings={},
                manifest=manifest,
                spec=spec,
                options=options,
            )
        ),
        render_section(
            SectionContext(
                section_id="global.disclaimer",
                readings={},
                manifest=manifest,
                spec=spec,
                options=options,
            )
        ),
    ]
    return parts


def _is_synthetic(candidate: Any) -> bool:
    return bool(_get(_get(candidate, "meta"), "data_synthetic", False))


def _ordered_candidates(candidates: Sequence[Any]) -> List[Tuple[int, Any]]:
    """按 rank 排序；没有 rank 的保持输入顺序。返回 [(展示序号, candidate)]。"""
    indexed = list(enumerate(candidates))
    indexed.sort(
        key=lambda pair: (
            _numeric_or_none(_get(pair[1], "rank")) is None,
            _numeric_or_none(_get(pair[1], "rank")) or 0.0,
            pair[0],
        )
    )
    return [(position + 1, candidate) for position, (_, candidate) in enumerate(indexed)]


def _numeric_or_none(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # 过滤 NaN


def _candidate_display(candidate: Any) -> str:
    instrument = _get(candidate, "instrument")
    return fmt_text(_get(instrument, "display"), fmt_text(_get(instrument, "symbol")))


def _strength_reading(candidate: Any, level: str) -> Any:
    technical = _technical_dimension(candidate)
    readings = _get(technical, "readings")
    strength = _get(readings, "strength")
    levels = _get(strength, "levels")
    if isinstance(levels, dict):
        return levels.get(level)
    return None


def _level_reading(candidate: Any, level: str) -> Any:
    technical = _technical_dimension(candidate)
    readings = _get(technical, "readings")
    levels = _get(readings, "levels")
    if isinstance(levels, dict):
        return levels.get(level)
    return None


def _evidence_one_line(candidate: Any, limit: int = 48) -> str:
    technical = _technical_dimension(candidate)
    evidence = _as_list(_get(technical, "evidence"))
    text = fmt_text(evidence[0], "") if evidence else ""
    if not text:
        return DASH
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _strength_state_cell(candidate: Any) -> Any:
    """清单表的“力度状态”列：优先段，其次势。"""
    for level in ("段", "势"):
        reading = _strength_reading(candidate, level)
        if reading is not None:
            state = fmt_text(_get(reading, "state"), "")
            if state:
                kind = "up" if state in ("极强", "强") else ("down" if state in ("弱", "极弱") else "")
                return badge(state, kind)
    return DASH


def _render_selection_table(screen: Optional[ScreenResult], selected: Sequence[Any]) -> str:
    rows: List[List[Any]] = []
    for position, candidate in _ordered_candidates(selected):
        instrument = _get(candidate, "instrument")
        rows.append(
            [
                fmt_int(_get(candidate, "rank")) if _get(candidate, "rank") is not None else fmt_int(position),
                fmt_text(_get(instrument, "symbol")),
                fmt_text(_get(instrument, "name")),
                fmt_num(_get(candidate, "score")),
                dir_chip(_direction_of(_level_reading(candidate, "分型"))),
                dir_chip(_direction_of(_level_reading(candidate, "笔"))),
                dir_chip(_direction_of(_level_reading(candidate, "段"))),
                dir_chip(_direction_of(_level_reading(candidate, "势"))),
                _strength_state_cell(candidate),
                _evidence_one_line(candidate),
            ]
        )
    parts = [
        '<section id="sec-global-selection" class="sec sec-global-selection" data-section="global.selection">',
        "<h2>选中清单</h2>",
    ]
    if rows:
        parts.append(
            table(
                ["排名", "代码", "名称", "分数", "分型", "笔", "段", "势", "力度状态", "证据摘要"],
                rows,
            )
        )
    else:
        parts.append(f'<p class="dash">{DASH} 无入选标的。请检查规格、数据与筛选规则。</p>')
    rejected = _as_list(_get(screen, "rejected"))
    if rejected:
        parts.append(
            f'<p class="note">{esc(f"另有 {len(rejected)} 个标的不在选中清单中（摘要见 CSV 明细）。")}</p>'
        )
    parts.append("</section>")
    return "".join(parts)


def _direction_of(reading: Any) -> int:
    try:
        return int(_get(reading, "direction", 0))
    except (TypeError, ValueError):
        return 0


def _render_compact_cards(selected: Sequence[Any]) -> str:
    parts = [
        '<section id="sec-global-cards" class="sec sec-global-cards" data-section="global.cards">',
        f"<h2>读数卡（前 {len(selected)} 个）</h2>" if selected else "<h2>读数卡</h2>",
    ]
    if not selected:
        parts.append(f'<p class="dash">{DASH} 无入选标的，未生成读数卡。</p>')
        parts.append("</section>")
        return "".join(parts)
    cards: List[str] = ['<div class="cards">']
    for position, candidate in _ordered_candidates(selected):
        cards.append(_render_card(position, candidate))
    cards.append("</div>")
    parts.extend(cards)
    if len(selected) >= MAX_COMPACT_CARDS:
        parts.append(
            f'<p class="note">{esc("HTML 只展开前 10 个标的；完整读数与其余标的见 CSV 明细。")}</p>'
        )
    parts.append("</section>")
    return "".join(parts)


def _render_card(position: int, candidate: Any) -> str:
    symbol = fmt_text(_get(_get(candidate, "instrument"), "symbol"), "")
    directions = "".join(
        f'<span class="dir-item">{esc(level)}{dir_chip(_direction_of(_level_reading(candidate, level)))}</span>'
        for level in ("分型", "笔", "段", "势")
    )
    strength_pieces: List[str] = []
    for level in ("段", "势"):
        reading = _strength_reading(candidate, level)
        if reading is None:
            strength_pieces.append(f"{level} {DASH}")
            continue
        strength_pieces.append(
            f"{level} {fmt_text(_get(reading, 'state'))}（同向比 {fmt_ratio(_get(reading, 'ratio_prev_same'))}）"
        )
    strength_line = "；".join(strength_pieces)
    technical = _technical_dimension(candidate)
    readings = _get(technical, "readings")
    strength = _get(readings, "strength")
    composite = fmt_num(_get(strength, "composite"))
    resonance = fmt_text(_get(strength, "resonance"))
    parts = [
        '<article class="rpt-card"',
        f' data-symbol="{esc(symbol)}">',
        '<div class="card-head">',
        f'<span class="card-rank">{position}</span>',
        f'<span class="card-name">{esc(_candidate_display(candidate))}</span>',
        f'<span class="card-score">{esc(fmt_num(_get(candidate, "score")))}</span>',
        "</div>",
        f'<div class="card-line"><span class="label">四层方向</span>{directions}</div>',
        f'<div class="card-line"><span class="label">力度</span>{esc(strength_line)}</div>',
        f'<div class="card-line"><span class="label">力度综合分</span>{esc(composite)}'
        f'<span class="label"> 共振</span>{esc(resonance)}</div>',
        _render_card_segments(candidate),
        "</article>",
    ]
    return "".join(parts)


def _render_card_segments(candidate: Any) -> str:
    """卡片内紧凑“最近 8 类区间”：每层最近一段。"""
    technical = _technical_dimension(candidate)
    readings = _get(technical, "readings")
    segments = _get(readings, "segments")
    if not isinstance(segments, dict) or not segments:
        return f'<p class="dash">{DASH} 无区间数据</p>'
    rows: List[List[Any]] = []
    for level in ("分型", "笔", "段", "势"):
        level_segments = _as_list(segments.get(level))
        if not level_segments:
            rows.append([level, DASH, DASH, DASH, DASH])
            continue
        segment = level_segments[-1]  # 最新一段在最后
        rel = _numeric_or_none(_get(segment, "mean_dev_rel"))
        rows.append(
            [
                level,
                f"{fmt_text(_get(segment, 'start_date'), DASH)} ~ {fmt_text(_get(segment, 'end_date'), DASH)}",
                fmt_text(_get(segment, "label")),
                fmt_pct(_get(segment, "change_pct")),
                fmt_num(abs(rel)) if rel is not None else DASH,
            ]
        )
    return table(["层级", "最近区间", "标签", "涨跌%", "power"], rows, cls="tbl-card")


def _resolve_csv_path(csv_path: Optional[str], manifest: Optional[RunManifest]) -> str:
    """CSV 明细路径提示：显式参数 > 运行清单备注里的 *.csv > 同目录默认文件名。

    最后一项只给**相对文件名**，不嵌入报告输出目录的绝对路径——否则同一输入
    在不同目录生成会得到不同字节，破坏确定性。
    """
    if csv_path:
        return str(csv_path)
    for note in _as_list(_get(manifest, "notes")):
        text = str(note)
        if ".csv" in text.lower():
            return text
    return "selected.csv（与本报告同目录）"


def _render_csv_section(
    screen: Optional[ScreenResult],
    selected: Sequence[Any],
    manifest: Optional[RunManifest],
    csv_path: Optional[str],
) -> str:
    resolved = _resolve_csv_path(csv_path, manifest)
    remaining = max(0, len(selected) - MAX_COMPACT_CARDS)
    if remaining:
        lead = f"HTML 只展开前 {MAX_COMPACT_CARDS} 个标的，其余 {remaining} 个标的的读数与全部明细见 CSV。"
    else:
        lead = "HTML 展示全部入选标的的清单与前 10 个读数卡；完整明细见 CSV。"
    rejected_count = len(_as_list(_get(screen, "rejected")))
    rejected_note = f"另有 {rejected_count} 个被否决标的的摘要见 CSV。" if rejected_count else ""
    return "".join(
        [
            '<section id="sec-global-csv" class="sec sec-global-csv" data-section="global.csv">',
            "<h2>明细 CSV</h2>",
            f'<p>CSV 明细路径：<code>{esc(resolved or DASH)}</code></p>',
            f'<p class="note">{esc(lead + rejected_note)}</p>',
            "</section>",
        ]
    )


# ---------------------------------------------------------------------------
# 页面装配
# ---------------------------------------------------------------------------
def _date_part(text: str) -> str:
    match = _DATE_RE.search(str(text or ""))
    if match:
        return match.group(0)
    return dt.date.today().isoformat()


def _default_page_title(
    mode: str,
    candidate: Optional[Candidate],
    screen: Optional[ScreenResult],
    generated_at: str,
) -> str:
    date = _date_part(generated_at)
    if mode == "candidate" and candidate is not None:
        return f"TAS 技术面分析报告 · {_candidate_display(candidate)} · {date}"
    count = len(_as_list(_get(screen, "selected")))
    return f"TAS 技术面选股报告 · 入选 {count} 个 · {date}"


def _compose_page_title(
    title: str,
    mode: str,
    candidate: Optional[Candidate],
    screen: Optional[ScreenResult],
    generated_at: str,
) -> str:
    """页面 ``<title>``：始终含技能名与日期。

    默认标题已含“TAS + 日期”；调用方传自定义 ``title`` 时也补齐这两项，
    保证报告文件可被识别来源与数据日期（API.md §5 版面要求）。
    """
    date = _date_part(generated_at)
    base = (
        title.strip()
        if isinstance(title, str) and title.strip()
        else _default_page_title(mode, candidate, screen, generated_at)
    )
    if "TAS" not in base:
        base = f"TAS {base}"
    if date not in base:
        base = f"{base} · {date}"
    return base


def _footer(generated_at: str) -> str:
    text = (
        f"TAS 技术面分析与选股技能 v{SKILL_VERSION} · 契约 v{CONTRACT_VERSION} · "
        f"生成时间 {generated_at} · 仅用于技术面分析，不构成投资建议"
    )
    return f'<footer class="rpt-foot">{esc(text)}</footer>'


def _assemble(page_title: str, body: Sequence[str], generated_at: str) -> str:
    """拼装完整 HTML。``<meta charset>`` 必须在最前；样式内联；无外部资源。"""
    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="zh-CN">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{esc(page_title)}</title>",
            "<style>",
            _CSS,
            "</style>",
            "</head>",
            "<body>",
            '<div class="rpt-page">',
            '<main class="rpt-main">',
            *body,
            "</main>",
            _footer(generated_at),
            "</div>",
            "</body>",
            "</html>",
            "",
        ]
    )


__all__ = [
    "render_report",
    "MAX_COMPACT_CARDS",
    "MAX_SINGLE_REPORT_BYTES",
]
