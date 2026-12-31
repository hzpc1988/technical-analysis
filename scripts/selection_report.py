#!/usr/bin/env python3
"""把选股扫描结果与 HTML 卡片数据整理为结构化 CSV。

HTML 卡片使用 ``current_full.json`` 中的展示分组、技术条件和财务指标；
本模块只从这两份已经生成的数据装配 CSV，不重新计算、不改变选股结果。
"""
from __future__ import annotations

from typing import Any, Dict, List

from scripts.build_current_records import selection_sort_key


CSV_HEADER = [
    "序号", "代码", "名称", "命中组", "技术条件",
    "TTM_Q-2(亿元)", "TTM_Q-1(亿元)", "TTM_本季(亿元)",
    "TTM环比_Q-2(%)", "TTM环比_Q-1(%)", "TTM环比_本季(%)",
    "单季同比_Q-2(%)", "单季同比_Q-1(%)", "单季同比_本季(%)",
    "最新价", "涨跌幅(%)", "数据状态", "不可判断组",
]


def _at(values: Any, index: int) -> Any:
    if not isinstance(values, (list, tuple)) or index >= len(values):
        return None
    return values[index]


def _csv_money(value: Any) -> str:
    return "" if value is None else f"{float(value):.2f}"


def _csv_rate(value: Any) -> str:
    return "" if value is None else f"{float(value):.1f}"


def _group_display(group: str, group_labels: Dict[str, Any]) -> str:
    label = group_labels.get(group) or {}
    return str(label.get("short") or label.get("full") or group)


def build_report_records(scan: Dict[str, Any], current: Dict[str, Any]) -> List[Dict[str, Any]]:
    """按 HTML 行顺序、一行一个「标的 × 命中组」展开，供 CSV 明细使用。"""
    hits_by_symbol = {
        str(hit.get("symbol")): hit
        for hit in (scan.get("hits") or [])
        if hit.get("symbol")
    }
    labels = current.get("group_labels") or {}
    records: List[Dict[str, Any]] = []
    for rank, row in enumerate(sorted(current.get("rows") or [], key=selection_sort_key), 1):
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
        status = str(row.get("status") or "未核验（无证据状态）")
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
                "unavailable_groups": list(row.get("unavailable_groups") or []),
            })
    return records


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
            "、".join(record["unavailable_groups"]),
        ])
    return rows


__all__ = [
    "CSV_HEADER",
    "build_report_records",
    "build_csv_rows",
]
