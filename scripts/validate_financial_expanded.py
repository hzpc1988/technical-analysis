#!/usr/bin/env python3
"""财务条件全期双查：TDX vs 东财，逐期比较。

比较对象：
- TTM 扣非：8 个报告期（2026Q3 回溯到 2024FY）；
- 单季扣非：7 个报告期（2026Q3 回溯到 2025Q1）；
- 容差严格 0.1%。

输入：财务候选 JSON（含 ttm/single 数组）。
输出：每个候选的逐期差异；只有全部期次都在 0.1% 内才算一致。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(r"C:\Users\投资部\Documents\deepseek-harness\default-workspace\_eng2\build\repo")
for p in (str(ROOT), str(ENGINE)):
    if p not in sys.path:
        sys.path.insert(0, p)

PERIODS = ("2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30",
           "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")


def _prev_quarter(date: str) -> Optional[str]:
    y, m = int(date[:4]), int(date[5:7])
    if m == 3:
        return None
    mm, dd = {6: ("03", 31), 9: ("06", 30), 12: ("09", 30)}[m]
    return f"{y}-{mm}-{dd:02d}"


def _eastmoney_values(code: str, by_date: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
    cum = {}
    for date in PERIODS:
        row = by_date.get(date, {}).get(code)
        if row is None:
            continue
        value = row.get("DEDUCT_PARENT_NETPROFIT")
        if value is None:
            continue
        try:
            cum[date] = float(value)
        except (TypeError, ValueError):
            pass
    return cum


def _em_single(cum: Dict[str, float], date: str) -> Optional[float]:
    cur = cum.get(date)
    if cur is None:
        return None
    prev = cum.get(_prev_quarter(date)) if _prev_quarter(date) else None
    if date.endswith("03-31"):
        return cur
    if prev is None:
        return None
    return cur - prev


def _em_ttm(cum: Dict[str, float], date: str) -> Optional[float]:
    cur = cum.get(date)
    if cur is None:
        return None
    if date.endswith("12-31"):
        return cur
    y = int(date[:4])
    fy = cum.get(f"{y - 1}-12-31")
    same = cum.get(f"{y - 1}-{date[5:]}")
    if fy is None or same is None:
        return None
    return cur + fy - same


def _rel(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None or max(abs(a), abs(b)) == 0:
        return None
    return abs(a - b) / max(abs(a), abs(b))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="validate_financial_expanded")
    parser.add_argument("--candidates", default="reports/fin_screen_all/financial_candidates.json")
    parser.add_argument("--out-dir", default="reports/fin_validation_expanded")
    args = parser.parse_args(argv)
    started = time.time()
    payload = json.loads(Path(args.candidates).read_text(encoding="utf-8"))
    rows = payload.get("candidates") or []
    import screener

    by_date: Dict[str, Dict[str, Any]] = {}
    for date in PERIODS:
        total, data = screener.fetch_date("income", date)
        by_date[date] = data
        print(f"[东财] {date}: {total} 行", flush=True)

    results = []
    for row in rows:
        code = str(row["code"]).zfill(6)
        cum = _eastmoney_values(code, by_date)
        ttm_tdx = row.get("ttm") or []
        single_tdx = row.get("single") or []
        ttm_diffs = []
        for offset in range(8):
            date = PERIODS[8 - offset] if False else None
        # TDX ttm[0..7] = 2026-09-30 回溯到 2024-12-31
        ttm_dates = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31",
                     "2025-09-30", "2025-06-30", "2025-03-31", "2024-12-31"]
        for offset, date in enumerate(ttm_dates):
            tdx = ttm_tdx[offset] if offset < len(ttm_tdx) else None
            tdx = None if tdx is None else float(tdx) * 1e4
            em = _em_ttm(cum, date)
            rel = _rel(tdx, em)
            if rel is not None and rel > 0.001:
                ttm_diffs.append({"date": date, "tdx": tdx, "east": em, "rel_pct": round(rel * 100, 4)})
        single_dates = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31",
                        "2025-09-30", "2025-06-30", "2025-03-31"]
        single_diffs = []
        for offset, date in enumerate(single_dates):
            tdx = single_tdx[offset] if offset < len(single_tdx) else None
            tdx = None if tdx is None else float(tdx)
            em = _em_single(cum, date)
            rel = _rel(tdx, em)
            if rel is not None and rel > 0.001:
                single_diffs.append({"date": date, "tdx": tdx, "east": em, "rel_pct": round(rel * 100, 4)})
        results.append({
            "symbol": row["symbol"], "code": code,
            "ttm_diffs": ttm_diffs, "single_diffs": single_diffs,
            "consistent": not ttm_diffs and not single_diffs,
        })

    counts = Counter("一致" if r["consistent"] else "有差异" for r in results)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "expanded_validation.json").write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "tolerance": "0.1%",
        "compared": {"ttm_points": 8, "single_points": 7},
        "candidates": len(results),
        "counts": dict(counts),
        "results": results,
        "elapsed_s": round(time.time() - started, 1),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"候选 {len(results)} · {dict(counts)} · {time.time()-started:.1f}s → {out}", flush=True)
    for r in results:
        if not r["consistent"]:
            print(f"  {r['symbol']} TTM差异{len(r['ttm_diffs'])} 单季差异{len(r['single_diffs'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
