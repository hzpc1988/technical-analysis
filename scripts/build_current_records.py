#!/usr/bin/env python3
"""把最新技术扫描结果 + 财务候选装配成卡片渲染数据（动态数量）。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

from scripts._atomic import write_json_atomic, write_text_atomic  # noqa: E402
ROOT = Path(__file__).resolve().parents[1]
from tas.build_info import output_meta  # noqa: E402
OUT = ROOT / "reports/realtime"

GROUP_META = {
    "第1组": ("64N", "32N", "16N", "4N", "1N"),
    "第2组": ("128N", "64N", "32N", "8N", "2N"),
    "第3组": ("256N", "128N", "64N", "16N", "4N"),
}

NEW_GROUP_META = {
    "新第1组": ("64N", "32N", "16N", "4N", "1N"),
    "新第2组": ("128N", "64N", "32N", "8N", "2N"),
    "新第3组": ("256N", "128N", "64N", "16N", "4N"),
}

GROUP_ORDER = ("第1组", "第2组", "第3组", "新第1组", "新第2组", "新第3组")
GROUP_DISPLAY = {
    "第1组": ("势上段下·1组", "势上段下·1组"),
    "第2组": ("势上段下·2组", "势上段下·2组"),
    "第3组": ("势上段下·3组", "势上段下·3组"),
    "新第1组": ("势上段上·1组", "势上段上·1组"),
    "新第2组": ("势上段上·2组", "势上段上·2组"),
    "新第3组": ("势上段上·3组", "势上段上·3组"),
}


def selection_sort_key(row: Dict[str, Any]):
    """与 HTML 卡片的浏览器端排序保持一致，供展示数据与 CSV 共用。"""
    ttm = row.get("ttm") or [None, None, None, None]
    gains = row.get("g") or [None, None, None]
    latest_ttm = ttm[3] if len(ttm) > 3 else None
    latest_g = gains[0] if gains else None
    return (
        latest_ttm is None,
        -(float(latest_ttm) if latest_ttm is not None else 0.0),
        latest_g is None,
        -(float(latest_g) if latest_g is not None else 0.0),
        -(float(gains[1]) if len(gains) > 1 and gains[1] is not None else 0.0),
        -(float(gains[2]) if len(gains) > 2 and gains[2] is not None else 0.0),
        str(row.get("symbol", "")),
    )


def _branch_text(big: str, small: str, detail: dict) -> str:
    """按实际命中分支生成卡片显示，不把向上/向下混成同一个通用后缀。"""
    big_dir = detail.get("big_dir")
    if big_dir == -1:
        return f"{big}↓/{small}↓/DBL_{big}/DBL_{small}"
    if big_dir == 1:
        return f"{big}↑（DBL_{big}）/{small}①↓"
    return f"DBL_{big}/DBL_{small}"


def _new_branch_text(group: str, anchor: str, big: str, small: str, detail: dict) -> str:
    if detail.get("case") == "情形1" or detail.get("big_dir") == -1:
        return f"{big}↓①/{('DBL_' + small)}"
    if detail.get("case") == "情形2" or detail.get("big_dir") == 1:
        return f"{big}↑（前次{big}↓为{anchor}↑以来首次）/{small}①↓"
    return f"主组条件"


def _tech_text(high: str, low: str, duan: str, big: str, small: str, detail: dict, *, new: bool = False) -> str:
    if new:
        base = f"{high}↑ + JX_{high} + {low}↑ + JX_{low} + {duan}↑"
        return f"{base} + {_new_branch_text('', duan, big, small, detail)}"
    base = f"{high}↑ + JX_{high} + {low}↑ + JX_{low} + {duan}↓"
    return f"{base} + {_branch_text(big, small, detail)}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", default=str(ROOT / "reports/realtime/realtime_scan.json"))
    ap.add_argument("--financial", default=str(ROOT / "reports/fin_screen_all/financial_candidates.json"))
    ap.add_argument("--names", default=str(ROOT / "reports/scan_all_a_tdx_financial_v4/scan_condition.json"))
    ap.add_argument("--cells", default=str(ROOT / "reports/cninfo_parser_v2/cells.json"))
    ap.add_argument("--out", default=str(ROOT / "reports/realtime/current_full.json"))
    args = ap.parse_args()

    scan = json.loads(Path(args.scan).read_text(encoding="utf-8"))
    fin = {x["symbol"]: x for x in json.loads(Path(args.financial).read_text(encoding="utf-8"))["candidates"]}
    names = {h["symbol"]: h.get("name", h["symbol"]) for h in json.loads(Path(args.names).read_text(encoding="utf-8"))["hits"]}
    cells = json.loads(Path(args.cells).read_text(encoding="utf-8"))["cells"]
    restated = {c["symbol"] for c in cells if c.get("status") in ("restated", "missing")}

    rows: List[Dict[str, Any]] = []
    for h in scan["hits"]:
        symbol = h["symbol"]
        f = fin.get(symbol, {})
        ttm_raw = list(f.get("ttm") or [])
        single_raw = list(f.get("single") or [])
        ttm_raw += [None] * max(0, 8 - len(ttm_raw))
        single_raw += [None] * max(0, 7 - len(single_raw))
        groups = h["condition"]["matched_groups"]
        group_rows = []
        for g in groups:
            is_new = g.startswith("新")
            high, low, duan, big, small = (NEW_GROUP_META if is_new else GROUP_META)[g]
            detail = (
                (h.get("condition", {}).get("new_groups", {}) if is_new else h.get("condition", {}).get("groups", {})) or {}
            ).get(g) or {}
            branch = _new_branch_text(g, duan, big, small, detail) if is_new else _branch_text(big, small, detail)
            short, full = GROUP_DISPLAY[g]
            group_rows.append({
                "group": g,
                "group_short": short,
                "group_full": full,
                "tech": _tech_text(high, low, duan, big, small, detail, new=is_new),
                "branch": branch,
            })
        is_restated = symbol in restated
        name = next((x for x in (names.get(symbol), h.get("name"), f.get("name")) if x and x != symbol), symbol)
        rows.append({
            "symbol": symbol,
            "code": symbol[2:] if symbol[:2] in ("sh", "sz") else symbol,
            "name": name,
            "groups": groups,
            "group_rows": group_rows,
            "status": "巨潮原值支持TDX（东财重述）" if is_restated else "TDX/东财全期一致",
            "restated": is_restated,
            # 卡片固定为：TTM=[2025FY,Q1,Q2,Q3]；单季=[2025Q1,Q2,Q3,2026Q1,Q2,Q3]
            "ttm": [None if v is None else float(v) / 1e4 for v in (ttm_raw[3], ttm_raw[2], ttm_raw[1], ttm_raw[0])],
            "g": [f.get("g1"), f.get("g2"), f.get("g3")],
            "single": [None if v is None else float(v) / 1e8 for v in (single_raw[6], single_raw[5], single_raw[4], single_raw[2], single_raw[1], single_raw[0])],
            "g4": list(f.get("g4") or [None, None, None]),
            "tags": [],
        })

    rows = sorted(rows, key=selection_sort_key)
    as_of = str(scan.get("as_of") or "")
    if not as_of and scan.get("hits"):
        as_of = max(str(h.get("data_last_date") or "") for h in scan["hits"])
    payload = {
        "count": len(rows),
        "meta": {**output_meta(mode="local_tdx", as_of=as_of, data_sources=["tdx", "tencent"], financial_period="unknown"), "status": ("empty" if not rows else "ok")},
        "as_of": as_of,
        "group_order": list(GROUP_ORDER),
        "group_labels": {g: {"short": GROUP_DISPLAY[g][0], "full": GROUP_DISPLAY[g][1]} for g in GROUP_ORDER},
        "rows": rows,
    }
    write_json_atomic(Path(args.out), payload)
    print("written", args.out, "count", len(rows), "as_of", payload["as_of"])


if __name__ == "__main__":
    main()
