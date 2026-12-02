#!/usr/bin/env python3
"""把最新技术扫描结果 + 财务候选装配成卡片渲染数据（动态数量）。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/final_selection_20261201_plus"

GROUP_META = {
    "第1组": ("64N", "32N", "16N", "DBL_4N/1N"),
    "第2组": ("128N", "64N", "32N", "DBL_8N/2N"),
    "第3组": ("256N", "128N", "64N", "DBL_16N/4N"),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", default=str(ROOT / "reports/final_selection_20261127_dbl_all/scan_condition.json"))
    ap.add_argument("--financial", default=str(ROOT / "reports/fin_screen_all/financial_candidates.json"))
    ap.add_argument("--names", default=str(ROOT / "reports/scan_all_a_tdx_financial_v4/scan_condition.json"))
    ap.add_argument("--cells", default=str(ROOT / "reports/cninfo_parser_v2/cells.json"))
    ap.add_argument("--out", default=str(ROOT / "reports/final_selection_20261201_plus/current_full.json"))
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
            high, low, duan, dbl = GROUP_META[g]
            group_rows.append({
                "group": g,
                "shi": f"{high} ↗ + JX_{high}",
                "next_shi": f"{low} ↗ + JX_{low}",
                "duan": f"{duan} ↘",
                "dbl": dbl,
            })
        is_restated = symbol in restated
        rows.append({
            "symbol": symbol,
            "code": symbol[2:] if symbol[:2] in ("sh", "sz") else symbol,
            "name": names.get(symbol, symbol),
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

    def sort_key(r: Dict[str, Any]):
        ttm = r.get("ttm") or [None, None, None, None]
        g = r.get("g") or [None, None, None]
        latest = ttm[3] if len(ttm) > 3 else None
        return (
            latest is None,
            -(float(latest) if latest is not None else 0.0),
            g[0] is None,
            -(float(g[0]) if g[0] is not None else 0.0),
            str(r.get("symbol", "")),
        )

    rows = sorted(rows, key=sort_key)
    as_of = str(scan.get("as_of") or "")
    if not as_of and scan.get("hits"):
        as_of = max(str(h.get("data_last_date") or "") for h in scan["hits"])
    payload = {"count": len(rows), "as_of": as_of, "rows": rows}
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("written", args.out, "count", len(rows), "as_of", payload["as_of"])


if __name__ == "__main__":
    main()
