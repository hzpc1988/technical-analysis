"""报告层 · 单标的单文件 HTML 报告编排。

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

from ..contracts.results import Candidate, DimensionResult, RunManifest
from ..version import CONTRACT_VERSION, SKILL_VERSION
from .base import SectionContext, render_section
from .format import (
    DASH,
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
# 对外入口（单标的报告）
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
    """生成单标的单文件 HTML 报告并落盘，返回报告路径。"""
    register_builtin_sections()  # 幂等：即使 bootstrap 未调用也不会整页走兜底
    if not isinstance(items, Candidate):
        raise TypeError(f"render_report 只接受 Candidate（单标的分析结果）；收到 {type(items).__name__}")
    candidate = items
    generated = generated_at or dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    page_title = _compose_page_title(title, candidate, generated)
    body = _render_candidate_body(candidate, manifest, spec, generated, page_title)
    document = _assemble(page_title, body, generated)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document, encoding="utf-8", newline="\n")
    return target


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _technical_dimension(candidate: Any) -> Optional[DimensionResult]:
    dimensions = _get(candidate, "dimensions")
    if isinstance(dimensions, dict):
        return dimensions.get("technical")
    return None


def _dimension_for_section(candidate: Any, section_id: str, technical: Any) -> Any:
    prefix = section_id.split(".", 1)[0]
    if prefix == "global":
        return technical
    dimensions = _get(candidate, "dimensions")
    if isinstance(dimensions, dict) and prefix in dimensions:
        return dimensions[prefix]
    return technical


def _dimension_section_ids(candidate: Any, dimension_id: str, fallback: Sequence[str]) -> List[str]:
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
    ordered: List[str] = ["global.header", "global.verdict"]
    ordered.extend(_dimension_section_ids(candidate, "technical", DEFAULT_TECHNICAL_SECTIONS))
    dimensions = _get(candidate, "dimensions")
    if isinstance(dimensions, dict):
        for dimension_id in dimensions:
            if dimension_id == "technical":
                continue
            ordered.extend(_dimension_section_ids(candidate, dimension_id, (f"{dimension_id}.summary",)))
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
    options = {"mode": "candidate", "generated_at": generated_at, "page_title": page_title}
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


def _candidate_display(candidate: Any) -> str:
    instrument = _get(candidate, "instrument")
    return fmt_text(_get(instrument, "display"), fmt_text(_get(instrument, "symbol")))


def _date_part(text: str) -> str:
    match = _DATE_RE.search(str(text or ""))
    return match.group(0) if match else dt.date.today().isoformat()


def _compose_page_title(title: str, candidate: Optional[Candidate], generated_at: str) -> str:
    date = _date_part(generated_at)
    base = title.strip() if isinstance(title, str) and title.strip() else f"TAS 技术面分析报告 · {_candidate_display(candidate)} · {date}"
    if "TAS" not in base:
        base = f"TAS {base}"
    if date not in base:
        base = f"{base} · {date}"
    return base


def _footer(generated_at: str) -> str:
    text = (
        f"TAS 技术面分析技能 v{SKILL_VERSION} · 契约 v{CONTRACT_VERSION} · "
        f"生成时间 {generated_at} · 仅用于技术面分析，不构成投资建议"
    )
    return f'<footer class="rpt-foot">{esc(text)}</footer>'


def _assemble(page_title: str, body: Sequence[str], generated_at: str) -> str:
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


__all__ = ["render_report"]
