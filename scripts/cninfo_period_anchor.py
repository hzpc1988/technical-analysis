#!/usr/bin/env python3
"""逐期巨潮锚定（快速版）：用东财目标值在巨潮 PDF 里定位同一个数。

用途：仅对 TDX/东财差异期；不做全量 PDF 解析。
- 东财目标值只做导航；
- 巨潮 PDF 文本中出现同一数，且附近有“扣除非经常性损益” → 锚定；
- 找不到 → 该期未锚定，不用其他源顶替。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(r"C:\Users\投资部\Documents\deepseek-harness\default-workspace\_eng2\build\repo")
for p in (str(ROOT), str(ENGINE)):
    if p not in sys.path:
        sys.path.insert(0, p)

PERIODS = ("2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30",
           "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")


def _cninfo_pdf_urls(code: str) -> Dict[str, str]:
    import collectors
    from constants import CNINFO_STATIC_BASE

    org_id = collectors._cninfo_org_id(code)
    if not org_id:
        return {}
    column = collectors._cninfo_column(code)
    plate = collectors._cninfo_plate(code)
    anns = []
    for page in range(1, 8):
        response = collectors._cninfo_post(
            "https://www.cninfo.com.cn/new/hisAnnouncement/query",
            data={"pageNum": page, "pageSize": 30, "column": column, "plate": plate,
                  "stock": f"{code},{org_id}", "tabName": "fulltext",
                  "category": "category_yjdbg_szsh;category_sjdbg_szsh;category_bndbg_szsh;category_ndbg_szsh;",
                  "seDate": ""},
        )
        payload = response.json() if response.status_code == 200 else {}
        items = payload.get("announcements") or []
        if not items:
            break
        anns.extend(items)
        if not payload.get("hasMore", False):
            break
    best: Dict[str, tuple] = {}
    for ann in anns:
        title = ann.get("announcementTitle") or ""
        if not collectors._is_periodic_report_title(title):
            continue
        if any(word in title for word in ("摘要", "英文", "已取消")):
            continue
        period = collectors._period_from_title(title)
        if period not in PERIODS:
            continue
        amended = collectors._is_amended_title(title)
        url = CNINFO_STATIC_BASE + (ann.get("adjunctUrl") or "")
        if period not in best or (amended and not best[period][1]):
            best[period] = (url, amended)
    return {p: v[0] for p, v in best.items()}


def _pdf_text(url: str) -> str:
    import pymupdf

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = urllib.request.urlopen(req, timeout=60).read()
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        return "\n".join(page.get_text("text") for page in doc)
    finally:
        doc.close()


def _variants(value: float) -> Iterable[str]:
    for v in (value, value / 1e4):
        yield f"{v:,.2f}"
        yield f"{v:.2f}"
        if abs(v - round(v)) < 1e-6:
            yield f"{int(round(v)):,}"
            yield str(int(round(v)))


def _anchor(text: str, target: float) -> bool:
    anchors = [m.start() for m in re.finditer("扣除非经常性损益", text)]
    if not anchors:
        return False
    for variant in _variants(target):
        for match in re.finditer(re.escape(variant), text):
            if any(abs(match.start() - a) <= 1500 for a in anchors):
                return True
    return False


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cninfo_period_anchor")
    parser.add_argument("--expanded", default="reports/fin_validation_expanded/expanded_validation.json")
    parser.add_argument("--financial", default="reports/scan_all_a_tdx_financial_v4/scan_condition.json")
    parser.add_argument("--out-dir", default="reports/cninfo_period_anchor")
    args = parser.parse_args(argv)
    started = time.time()
    expanded = json.loads(Path(args.expanded).read_text(encoding="utf-8"))
    financial = json.loads(Path(args.financial).read_text(encoding="utf-8"))
    final_symbols = {h["symbol"] for h in financial["hits"]}
    diffs = [r for r in expanded["results"] if not r["consistent"] and r["symbol"] in final_symbols]
    import screener

    east: Dict[str, Dict[str, Any]] = {}
    for date in PERIODS:
        _, rows = screener.fetch_date("income", date)
        east[date] = rows

    out_rows = []
    for index, row in enumerate(diffs, 1):
        code = str(row["code"]).zfill(6)
        dates = sorted({d["date"] for d in row["ttm_diffs"] + row["single_diffs"]})
        urls = _cninfo_pdf_urls(code)
        details = []
        for date in dates:
            target = (east.get(date, {}).get(code) or {}).get("DEDUCT_PARENT_NETPROFIT")
            url = urls.get(date)
            if target is None or not url:
                details.append({"date": date, "target": target, "anchored": False, "reason": "目标/URL缺失"})
                continue
            try:
                text = _pdf_text(url)
                ok = _anchor(text, float(target))
                details.append({"date": date, "target": target, "anchored": bool(ok), "reason": "" if ok else "目标数未在扣非附近出现"})
            except Exception as exc:  # noqa: BLE001
                details.append({"date": date, "target": target, "anchored": False, "reason": f"{type(exc).__name__}: {str(exc)[:80]}"})
        ok_all = all(x["anchored"] for x in details) if details else False
        out_rows.append({"symbol": row["symbol"], "code": code, "dates": details, "all_anchored": ok_all})
        print(f"[{index}/{len(diffs)}] {row['symbol']} 差异期 {len(dates)} 锚定 {sum(x['anchored'] for x in details)}", flush=True)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "count": len(out_rows),
              "all_anchored": sum(1 for r in out_rows if r["all_anchored"]),
              "rows": out_rows, "elapsed_s": round(time.time() - started, 1)}
    (out / "anchor.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out / "anchor.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["代码", "差异期数", "已锚定", "未锚定明细"])
        for r in out_rows:
            bad = [f"{x['date']}:{x['reason']}" for x in r["dates"] if not x["anchored"]]
            writer.writerow([r["symbol"], len(r["dates"]), sum(x["anchored"] for x in r["dates"]), "；".join(bad)])
    print(f"完成 {len(out_rows)} 只 · 全部锚定 {result['all_anchored']} · {time.time()-started:.1f}s → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
