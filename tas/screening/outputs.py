"""选股结果输出：固定文件名的四件套（全部覆盖写、可复现）。

- ``selected.csv``：入选明细（utf-8-sig，Excel 双击直接打开中文不乱码）
- ``rejected.csv``：被拒明细（哪条规则、为什么）
- ``results.json``：完整 ``ScreenResult.as_dict()``（跨技能 JSON 契约）
- ``summary.md``：人读摘要（运行参数、样本统计、Top N、降级项）

文件名固定是**对外接口**：报告层/CLI/文档都按这些名字找文件，改动须同步文档。
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ..contracts import Candidate, LEVELS, ScreenResult, direction_text, dump


#: 入选明细表头（顺序即 CSV 列顺序）
SELECTED_HEADERS: tuple = (
    "symbol",
    "name",
    "market",
    "score",
    "rank",
    "势方向",
    "段方向",
    "笔方向",
    "分型方向",
    "势力度",
    "段力度",
    "笔力度",
    "分型力度",
    "resonance",
    "flags",
    "last_date",
)

#: 被拒明细表头
REJECTED_HEADERS: tuple = ("symbol", "name", "rule_id", "reason")

#: 输出文件名（固定）
SELECTED_FILE = "selected.csv"
REJECTED_FILE = "rejected.csv"
RESULTS_FILE = "results.json"
SUMMARY_FILE = "summary.md"

#: selected.csv 的方向列顺序（与 API 文档一致：势 / 段 / 笔 / 分型）
_DIRECTION_LEVELS: tuple = ("势", "段", "笔", "分型")


# ---------------------------------------------------------------------------
# 读数提取（全部防御式：缺字段显示 “—”）
# ---------------------------------------------------------------------------
def _readings(candidate: Candidate) -> Dict[str, Any]:
    dim = candidate.dimension("technical")
    if dim is None:
        return {}
    data = getattr(dim, "readings", None)
    return dict(data) if isinstance(data, Mapping) else {}


def _mapping(value: Any) -> Dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _levels(candidate: Candidate) -> Dict[str, Dict[str, Any]]:
    raw = _mapping(_readings(candidate).get("levels"))
    return {level: _mapping(raw.get(level)) for level in LEVELS if isinstance(raw.get(level), Mapping)}


def _strength(candidate: Candidate) -> Dict[str, Any]:
    return _mapping(_readings(candidate).get("strength"))


def _strength_levels(candidate: Candidate) -> Dict[str, Dict[str, Any]]:
    raw = _mapping(_strength(candidate).get("levels"))
    return {level: _mapping(raw.get(level)) for level in LEVELS if isinstance(raw.get(level), Mapping)}


def _direction_word(value: Any) -> str:
    try:
        return direction_text(int(value))
    except (TypeError, ValueError):
        return "—"


def _state(candidate: Candidate, level: str) -> str:
    reading = _strength_levels(candidate).get(level) or {}
    state = reading.get("state")
    return str(state) if isinstance(state, str) and state else "—"


def _resonance(candidate: Candidate) -> str:
    resonance = _strength(candidate).get("resonance")
    return str(resonance) if isinstance(resonance, str) and resonance else "—"


def _flags(candidate: Candidate) -> str:
    """四层力度 flags 去重保序拼接（key flags）。"""
    collected: List[str] = []
    for level in LEVELS:
        reading = _strength_levels(candidate).get(level) or {}
        raw = reading.get("flags")
        if not isinstance(raw, (list, tuple)):
            continue
        for flag in raw:
            text = str(flag).strip()
            if text and text not in collected:
                collected.append(text)
    return "；".join(collected) if collected else "—"


def _score_text(value: Optional[float]) -> str:
    if value is None:
        return ""
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return ""


def _rank_text(value: Optional[int]) -> str:
    return "" if value is None else str(int(value))


def _last_date(candidate: Candidate) -> str:
    return str(candidate.meta.get("last_date", "") or "")


# ---------------------------------------------------------------------------
# CSV / JSON / Markdown
# ---------------------------------------------------------------------------
def _write_csv(path: Path, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(list(headers))
        for row in rows:
            writer.writerow(["" if value is None else str(value) for value in row])


def _selected_rows(result: ScreenResult) -> List[List[Any]]:
    rows: List[List[Any]] = []
    for candidate in result.selected:
        levels = _levels(candidate)
        rows.append(
            [
                candidate.instrument.symbol,
                candidate.instrument.name,
                candidate.instrument.market.value,
                _score_text(candidate.score),
                _rank_text(candidate.rank),
                *[_direction_word((levels.get(level) or {}).get("direction")) for level in _DIRECTION_LEVELS],
                *[_state(candidate, level) for level in _DIRECTION_LEVELS],
                _resonance(candidate),
                _flags(candidate),
                _last_date(candidate),
            ]
        )
    return rows


def _rejected_rows(result: ScreenResult) -> List[List[Any]]:
    rows: List[List[Any]] = []
    for item in result.rejected:
        rows.append(
            [
                item.get("symbol", ""),
                item.get("name", ""),
                item.get("rule_id", ""),
                item.get("reason", ""),
            ]
        )
    return rows


def _render_summary(result: ScreenResult) -> str:
    manifest = result.manifest
    lines: List[str] = []
    lines.append(f"# 技术面选股结果 · {result.spec_id} v{result.spec_version}")
    lines.append("")
    lines.append("## 运行信息")
    lines.append("")
    lines.append("| 项目 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 运行 id | {manifest.run_id if manifest else '—'} |")
    lines.append(f"| 生成时间 | {manifest.started_at if manifest else '—'} |")
    lines.append(f"| 分析日（as_of） | {result.as_of or '—'} |")
    lines.append(f"| 技能版本 | {manifest.skill_version if manifest else '—'} |")
    lines.append(f"| 契约版本 | {manifest.contract_version if manifest else '—'} |")
    lines.append(f"| 数据源 | {('、'.join(manifest.data_sources) if manifest and manifest.data_sources else '—')} |")
    lines.append(
        f"| 代码指纹 | {(manifest.code_fingerprint[:16] + '…') if manifest and manifest.code_fingerprint else '—'} |"
    )
    if manifest and manifest.data_fingerprint:
        lines.append(f"| 数据指纹 | {manifest.data_fingerprint[:16]}… |")
    lines.append("")
    lines.append("## 样本统计")
    lines.append("")
    passed = len(result.selected) + len(
        [item for item in result.rejected if str(item.get("rule_id", "")).startswith("select.")]
    )
    lines.append(f"- 股票池：{result.universe_size} 只")
    lines.append(f"- 完成分析：{result.analyzed} 只")
    lines.append(f"- 通过硬过滤与评分：{passed} 只")
    lines.append(f"- 入选：{len(result.selected)} 只")
    lines.append(f"- 被拒/未入选：{len(result.rejected)} 只")
    lines.append("")

    lines.append("## 入选清单（Top N）")
    lines.append("")
    if result.selected:
        lines.append("| 排名 | 代码 | 名称 | 综合分 | 势 | 段 | 笔 | 分型 | 共振 | 数据截止 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for candidate in result.selected:
            levels = _levels(candidate)
            directions = " | ".join(
                _direction_word((levels.get(level) or {}).get("direction")) for level in _DIRECTION_LEVELS
            )
            score = "—" if candidate.score is None else f"{float(candidate.score):.2f}"
            lines.append(
                f"| {candidate.rank if candidate.rank is not None else '—'} "
                f"| {candidate.instrument.symbol} | {candidate.instrument.name} "
                f"| {score} | {directions} | {_resonance(candidate)} | {_last_date(candidate)} |"
            )
    else:
        lines.append("（本次没有标的入选）")
    lines.append("")

    lines.append("## 拒绝原因分布")
    lines.append("")
    counts: Dict[str, int] = {}
    for item in result.rejected:
        rule_id = str(item.get("rule_id", "") or "unknown")
        counts[rule_id] = counts.get(rule_id, 0) + 1
    if counts:
        lines.append("| 规则 | 数量 |")
        lines.append("| --- | --- |")
        for rule_id in sorted(counts):
            lines.append(f"| {rule_id} | {counts[rule_id]} |")
    else:
        lines.append("（无）")
    lines.append("")

    lines.append("## 降级项")
    lines.append("")
    if result.degraded:
        for item in result.degraded:
            lines.append(f"- {item}")
    else:
        lines.append("（无）")
    lines.append("")
    if result.selected and any(bool(item.meta.get("data_synthetic")) for item in result.selected):
        lines.append("> 注意：本次入选标的包含合成数据（仅用于链路验证，不是真实行情）。")
        lines.append("")
    lines.append("## 说明")
    lines.append("")
    lines.append("- 综合分仅用于同一时点截面排序，不构成买卖建议，也不代表未来收益。")
    lines.append("- 规格、权重与阈值由 JSON 规格驱动；迭代请改 spec/ 并升 spec_version，不改代码。")
    lines.append("- 降级项如实记录在上方；planned 维度未实现即跳过，不产出假数据。")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 唯一对外入口
# ---------------------------------------------------------------------------
def write_outputs(result: ScreenResult, outdir: str | Path) -> Dict[str, Path]:
    """写出四件套；父目录自动创建，同名文件覆盖写。返回 ``{名称: 路径}``。"""
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    selected_path = out / SELECTED_FILE
    rejected_path = out / REJECTED_FILE
    results_path = out / RESULTS_FILE
    summary_path = out / SUMMARY_FILE

    _write_csv(selected_path, SELECTED_HEADERS, _selected_rows(result))
    _write_csv(rejected_path, REJECTED_HEADERS, _rejected_rows(result))
    dump(result, results_path, indent=2)
    summary_path.write_text(_render_summary(result), encoding="utf-8")
    return {
        "selected": selected_path,
        "rejected": rejected_path,
        "results": results_path,
        "summary": summary_path,
    }


__all__ = [
    "SELECTED_HEADERS",
    "REJECTED_HEADERS",
    "SELECTED_FILE",
    "REJECTED_FILE",
    "RESULTS_FILE",
    "SUMMARY_FILE",
    "write_outputs",
]
