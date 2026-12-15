#!/usr/bin/env python3
"""把选股扫描结果与 HTML 卡片数据整理为可读的 Markdown / CSV。

HTML 卡片使用 ``current_full.json`` 中的展示分组、技术条件和财务指标；
本模块只从这两份已经生成的数据装配文本报告，不重新计算、不改变选股结果。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Sequence


DEFAULT_GROUP_ORDER = (
    "第1组", "第2组", "第3组",
    "新第1组", "新第2组", "新第3组",
)

CSV_HEADER = [
    "序号", "代码", "名称", "命中组", "技术条件",
    "TTM_Q-2(亿元)", "TTM_Q-1(亿元)", "TTM_本季(亿元)",
    "TTM环比_Q-2(%)", "TTM环比_Q-1(%)", "TTM环比_本季(%)",
    "单季同比_Q-2(%)", "单季同比_Q-1(%)", "单季同比_本季(%)",
    "最新价", "涨跌幅(%)", "数据状态",
]


def _at(values: Any, index: int) -> Any:
    if not isinstance(values, (list, tuple)) or index >= len(values):
        return None
    return values[index]


def _money(value: Any) -> str:
    return "—" if value is None else f"{float(value):.2f}"


def _rate(value: Any, *, signed: bool = False) -> str:
    if value is None:
        return "—"
    return f"{float(value):+.1f}%" if signed else f"{float(value):.1f}%"


def _csv_money(value: Any) -> str:
    return "" if value is None else f"{float(value):.2f}"


def _csv_rate(value: Any) -> str:
    return "" if value is None else f"{float(value):.1f}"


def _triplet(values: Sequence[Any], formatter) -> str:
    padded = list(values[:3]) + [None] * max(0, 3 - len(values))
    return " / ".join(formatter(value) for value in padded)


def _date_text(as_of: str) -> str:
    value = str(as_of or "")
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if len(value) == 8 else "—"


def _period_text(period: Any) -> str:
    value = str(period or "").strip()
    return value if value and value.lower() not in {"unknown", "none", "—"} else "未注明"


def _cell(value: Any) -> str:
    """Markdown 表格单元格转义。"""
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _group_display(group: str, group_labels: Dict[str, Any]) -> str:
    label = group_labels.get(group) or {}
    return str(label.get("short") or label.get("full") or group)


def build_report_records(scan: Dict[str, Any], current: Dict[str, Any]) -> List[Dict[str, Any]]:
    """按 HTML 行顺序、一行一个「标的 × 命中组」展开，供 Markdown / CSV 共用。"""
    hits_by_symbol = {
        str(hit.get("symbol")): hit
        for hit in (scan.get("hits") or [])
        if hit.get("symbol")
    }
    labels = current.get("group_labels") or {}
    records: List[Dict[str, Any]] = []
    for rank, row in enumerate(current.get("rows") or [], 1):
        symbol = str(row.get("symbol") or "")
        hit = hits_by_symbol.get(symbol) or {}
        group_rows = {
            str(item.get("group")): item
            for item in (row.get("group_rows") or [])
            if item.get("group")
        }
        groups = row.get("groups") or []
        ttm = list(row.get("ttm") or [])
        gains = list(row.get("g") or [])
        single = list(row.get("single") or [])
        yoy = list(row.get("g4") or [])
        status = str(row.get("status") or ("巨潮原值支持TDX（东财重述）" if row.get("restated") else "TDX/东财全期一致"))
        for group in groups:
            group = str(group)
            group_row = group_rows.get(group) or {}
            records.append({
                "rank": rank,
                "symbol": symbol,
                "name": str(row.get("name") or hit.get("name") or symbol),
                "group": group,
                "group_label": _group_display(group, labels),
                "tech": str(group_row.get("tech") or ""),
                "branch": str(group_row.get("branch") or ""),
                "price": hit.get("price"),
                "pct": hit.get("pct"),
                "ttm": ttm,
                "g": gains,
                "single": single,
                "g4": yoy,
                "status": status,
                "restated": bool(row.get("restated")),
            })
    return records


def group_counts(records: Iterable[Dict[str, Any]], group_order: Sequence[str]) -> Dict[str, int]:
    order = list(group_order)
    counts = {group: 0 for group in order}
    for record in records:
        group = str(record.get("group") or "")
        if group in counts:
            counts[group] += 1
    return counts


def render_markdown(scan: Dict[str, Any], current: Dict[str, Any]) -> str:
    """生成与 HTML 卡片同分组、同技术条件、同财务口径的 Markdown 报告。"""
    meta = current.get("meta") or {}
    group_order = list(current.get("group_order") or DEFAULT_GROUP_ORDER)
    labels = current.get("group_labels") or {}
    records = build_report_records(scan, current)
    counts = group_counts(records, group_order)
    unique_count = len(current.get("rows") or [])
    sources = "、".join(str(item) for item in (meta.get("data_sources") or [])) or "—"
    lines = [
        "# 基础财务条件与技术条件选股",
        "",
        f"- 技术截止：{_date_text(str(current.get('as_of') or ''))} · 财务期：{_period_text(meta.get('financial_period') or current.get('financial_period'))}",
        f"- 版本：{meta.get('build_id') or '—'} · 模式：{meta.get('mode') or '—'} · 状态：{meta.get('status') or '—'} · 来源：{sources}",
        (
            f"- 筛选漏斗：候选 {scan.get('requested', '—')} → 有行情 {scan.get('quoted', '—')} "
            f"→ 已分析 {scan.get('analyzed', '—')} → 命中 **{unique_count}** 只；"
            f"数据不足 {scan.get('data_insufficient_count', 0)}，扫描错误 {len(scan.get('errors') or {})}"
        ),
        "- 技术条件：势上段下三组 OR 势上段上三组，任一组基础条件 + 对应分支全部成立。",
        "- 财务条件：CWTJ = TTM 环比 AND 单季同比。",
        "",
        "## 分组概览",
        "",
        "| 分组 | 命中数 |",
        "|---|---:|",
    ]
    for group in group_order:
        lines.append(f"| {_cell(_group_display(group, labels))} | {counts.get(group, 0)} |")
    lines.append("")
    lines.append(f"共 **{unique_count}** 只；同一标的命中多组时，在各组分别展示。")

    if not records:
        lines += ["", "本条件暂无命中标的。"]

    for group in group_order:
        items = [record for record in records if record["group"] == group]
        if not items:
            continue
        lines += [
            "",
            f"## {_cell(_group_display(group, labels))}（{len(items)} 只）",
            "",
            "| 序号 | 代码 | 名称 | 技术条件 | TTM 亿元（Q-2 / Q-1 / 本季） | TTM环比（Q-2 / Q-1 / 本季） | 单季同比（Q-2 / Q-1 / 本季） | 最新价 | 涨跌幅 | 数据状态 |",
            "|---:|---|---|---|---|---|---|---:|---:|---|",
        ]
        for record in items:
            ttm = record["ttm"]
            gains = record["g"]
            yoy = record["g4"]
            lines.append(
                "| {rank} | {symbol} | {name} | {tech} | {ttm} | {gains} | {yoy} | {price} | {pct} | {status} |".format(
                    rank=record["rank"],
                    symbol=_cell(record["symbol"]),
                    name=_cell(record["name"]),
                    tech=_cell(record["tech"]),
                    ttm=_triplet([_at(ttm, 1), _at(ttm, 2), _at(ttm, 3)], _money),
                    gains=_triplet([_at(gains, 2), _at(gains, 1), _at(gains, 0)], _rate),
                    yoy=_triplet([_at(yoy, 2), _at(yoy, 1), _at(yoy, 0)], _rate),
                    price=_money(record["price"]),
                    pct=_rate(record["pct"], signed=True),
                    status=_cell(record["status"]),
                )
            )

    lines += [
        "",
        "> 口径：只做技术条件与财务条件筛选，不预测收益，不构成投资建议。",
        "> 数据：本地前复权日线 + 腾讯当前行情；盘中为暂定信号，收盘后以完整日线重算为准。",
        "",
    ]
    return "\n".join(lines)


def build_csv_rows(scan: Dict[str, Any], current: Dict[str, Any]) -> List[List[Any]]:
    """生成与 HTML 同序、同分组、同财务口径的结构化明细表。"""
    rows: List[List[Any]] = []
    for record in build_report_records(scan, current):
        ttm = record["ttm"]
        gains = record["g"]
        yoy = record["g4"]
        rows.append([
            record["rank"],
            record["symbol"],
            record["name"],
            record["group_label"],
            record["tech"],
            _csv_money(_at(ttm, 1)),
            _csv_money(_at(ttm, 2)),
            _csv_money(_at(ttm, 3)),
            _csv_rate(_at(gains, 2)),
            _csv_rate(_at(gains, 1)),
            _csv_rate(_at(gains, 0)),
            _csv_rate(_at(yoy, 2)),
            _csv_rate(_at(yoy, 1)),
            _csv_rate(_at(yoy, 0)),
            _csv_money(record["price"]),
            _csv_rate(record["pct"]),
            record["status"],
        ])
    return rows


__all__ = [
    "DEFAULT_GROUP_ORDER",
    "CSV_HEADER",
    "build_report_records",
    "group_counts",
    "render_markdown",
    "build_csv_rows",
]
