#!/usr/bin/env python3
"""财务双查：通达信专业财务 vs 东财 DMSK。

用户口径（已确认）：
- 移除同花顺，不再做第三源硬门槛；
- 严格容差 0.1%；
- TDX 与东财 <=0.1% → 同源双查一致；
- >0.1% → 东财导航，巨潮目标报告锚定仲裁（最多 --max-cninfo 只）。

注意：TDX 与东财高度同值，本脚本的“一致”只能称“同源双查一致”，
不是独立双源确认。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(ROOT)

ENGINE = Path(r"C:\Users\投资部\Documents\deepseek-harness\default-workspace\_eng2\build\repo")
for p in (str(ROOT), str(ENGINE)):
    if p not in sys.path:
        sys.path.insert(0, p)

PERIODS = ("20240930", "20241231", "20250331", "20250630", "20250930",
           "20251231", "20260331", "20260630", "20260930")
LATEST = "2026-09-30"


def _q_prev(date: str) -> Optional[str]:
    y, m = int(date[:4]), int(date[5:7])
    if m == 3:
        return None
    mm, dd = {6: ("03", 31), 9: ("06", 30), 12: ("09", 30)}[m]
    return f"{y}-{mm}-{dd:02d}"


def _ttm_from_cum(cum: Dict[str, float], date: str) -> Optional[float]:
    y = int(date[:4])
    if date.endswith("12-31"):
        return cum.get(date)
    fy = cum.get(f"{y - 1}-12-31")
    same = cum.get(f"{y - 1}-{date[5:]}")
    cur = cum.get(date)
    if cur is None or fy is None or same is None:
        return None
    return cur + fy - same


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
            cum[f"{date[:4]}-{date[4:6]}-{date[6:]}"] = float(value)
        except (TypeError, ValueError):
            pass
    return cum


def _rel(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None or max(abs(a), abs(b)) == 0:
        return None
    return abs(a - b) / max(abs(a), abs(b))


def _within(a: Optional[float], b: Optional[float]) -> Optional[bool]:
    rel = _rel(a, b)
    return None if rel is None else rel <= 0.001


def _cninfo_ttm(code: str) -> Optional[float]:
    """东财导航目标期 → 巨潮扣非累计值 → TTM。"""
    import collectors

    data = collectors.fetch_cninfo_deduct(code, n_years=4) or {}
    cum = {str(k): float(v) for k, v in data.items() if v is not None}
    return _ttm_from_cum(cum, LATEST)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="validate_financial_sources")
    parser.add_argument("--financial-json", default="reports/scan_all_a_tdx_financial_v4/scan_condition.json")
    parser.add_argument("--out-dir", default="reports/fin_validation_tdx_east")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--max-cninfo", type=int, default=6)
    args = parser.parse_args(argv)
    started = time.time()
    payload = json.loads(Path(args.financial_json).read_text(encoding="utf-8"))
    hits = payload.get("hits") or []
    if args.limit:
        hits = hits[: args.limit]
    import screener

    by_date: Dict[str, Dict[str, Any]] = {}
    for date in PERIODS:
        total, rows = screener.fetch_date("income", f"{date[:4]}-{date[4:6]}-{date[6:]}")
        by_date[date] = rows
        print(f"[东财] {date}: {total} 行", flush=True)

    out_rows: List[Dict[str, Any]] = []
    cninfo_done = 0
    for index, hit in enumerate(hits, 1):
        code = str(hit.get("symbol", ""))[-6:]
        raw_ttm = (hit.get("financial", {}).get("ttm") or [None])
        tdx_ttm = raw_ttm[0] * 1e4 if raw_ttm and raw_ttm[0] is not None else None
        em_ttm = _ttm_from_cum(_eastmoney_values(code, by_date), LATEST)
        rel = _rel(tdx_ttm, em_ttm)

        status = "同源双查一致"
        reason = ""
        arbitration = None
        if tdx_ttm is None or em_ttm is None:
            status = "数据缺失"
            reason = "TDX 或东财缺最新 TTM"
        elif not _within(tdx_ttm, em_ttm):
            status = "待巨潮仲裁"
            reason = f"TDX vs 东财 {rel*100:.3f}% > 0.1%"
            if cninfo_done < args.max_cninfo:
                cninfo_done += 1
                try:
                    cn_ttm = _cninfo_ttm(code)
                    votes = {
                        "通达信": _rel(cn_ttm, tdx_ttm),
                        "东财": _rel(cn_ttm, em_ttm),
                    }
                    support = [k for k, v in votes.items() if v is not None and v <= 0.001]
                    arbitration = {
                        "cninfo_ttm": cn_ttm,
                        "votes": votes,
                        "support": support,
                    }
                    if support:
                        status = "巨潮支持" + "/".join(support)
                    else:
                        status = "巨潮不可判"
                except Exception as exc:  # noqa: BLE001
                    status = "巨潮不可判"
                    arbitration = {"error": f"{type(exc).__name__}: {str(exc)[:100]}"}

        out_rows.append({
            "symbol": hit.get("symbol"),
            "name": hit.get("name"),
            "tdx_ttm": tdx_ttm,
            "east_ttm": em_ttm,
            "tdx_vs_east_pct": None if rel is None else round(rel * 100, 4),
            "status": status,
            "reason": reason,
            "arbitration": arbitration,
        })
        if index % 20 == 0:
            print(f"[{index}/{len(hits)}] {time.time()-started:.0f}s", flush=True)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "TDX professional financial vs Eastmoney DMSK; CNINFO arbitration",
        "tolerance": "0.1% (relative), no extra rounding floor",
        "latest_period": LATEST,
        "count": len(out_rows),
        "cninfo_checked": cninfo_done,
        "rows": out_rows,
        "elapsed_s": round(time.time() - started, 1),
    }
    (out / "validation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out / "validation.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["代码", "名称", "TDX_TTM", "东财_TTM", "TDXvs东财%", "状态", "说明"])
        for row in out_rows:
            w.writerow([row["symbol"], row["name"], row["tdx_ttm"], row["east_ttm"], row["tdx_vs_east_pct"], row["status"], row["reason"]])
    from collections import Counter
    counts = Counter(r["status"] for r in out_rows)
    print(f"完成 {len(out_rows)} 只 · {dict(counts)} · 巨潮 {cninfo_done} 只 · {time.time()-started:.1f}s → {out}")
    for row in out_rows:
        if row["status"] not in ("同源双查一致",):
            print(f"  {row['symbol']} {row['name']}：{row['status']}（{row['reason']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
