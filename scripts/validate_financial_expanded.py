#!/usr/bin/env python3
"""财务条件全期双查：TDX 候选 vs 东财 DMSK 缓存，逐期比较。

比较对象：
- TTM 扣非：8 个报告期（2026Q3 回溯到 2024FY）；
- 单季扣非：7 个报告期（2026Q3 回溯到 2025Q1）；
- 总共 15 个点全部可比，且每点相对差不超过 0.1%，才记为一致。

TDX 候选和东财缓存都可来自仓库基线；本脚本不联网重抓财务文件。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.fin_validation import (  # noqa: E402
    DEFAULT_TOLERANCE,
    SINGLE_DATES,
    TTM_DATES,
    compare_candidate,
    load_dmsk_cache,
)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="validate_financial_expanded")
    parser.add_argument("--candidates", default="reports/fin_screen_all/financial_candidates.json")
    parser.add_argument("--east-cache", default="reports/tdx_financial_cache_east/dmsk_periods.json")
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    parser.add_argument("--out-dir", default="reports/fin_validation_expanded")
    args = parser.parse_args(argv)
    started = time.time()
    payload = json.loads(Path(args.candidates).read_text(encoding="utf-8"))
    rows = payload.get("candidates") or []
    if "tdx" not in str(payload.get("source") or "").lower():
        print(
            "候选财务来源不是通达信，不能用 TDX/东财双查；"
            "请先核对 financial_candidates.json 的 source。",
            file=sys.stderr,
        )
        return 2
    east = load_dmsk_cache(args.east_cache)

    results = []
    for row in rows:
        result = compare_candidate(row, east, tolerance=args.tolerance)
        results.append({"symbol": row["symbol"], "code": row.get("code"), **result})

    counts = Counter(r["status"] for r in results)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "expanded_validation.json").write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "tdx_financial_candidates_vs_eastmoney_dmsk_cache",
        "east_cache": str(args.east_cache),
        "tolerance": f"{args.tolerance * 100:g}%",
        "compared": {
            "ttm_points": len(TTM_DATES),
            "single_points": len(SINGLE_DATES),
            "rule": "15个点全部可比且每点相对差不超过容差，才记一致",
        },
        "candidates": len(results),
        "counts": dict(counts),
        "results": results,
        "elapsed_s": round(time.time() - started, 1),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"候选 {len(results)} · {dict(counts)} · {time.time()-started:.1f}s → {out}", flush=True)
    for result in results:
        if not result["consistent"]:
            print(
                f"  {result['symbol']} {result['status']} 差异{len(result['ttm_diffs']) + len(result['single_diffs'])}"
                f" 缺失{len(result['ttm_missing']) + len(result['single_missing'])}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
