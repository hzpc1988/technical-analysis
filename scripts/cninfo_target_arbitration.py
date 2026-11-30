#!/usr/bin/env python3
"""东财导航 → 巨潮目标报告锚定（只取 TTM 所需 3 期）。

对差异股，不做 8 年全量扫描；只取：
  最新三季报（2026-09-30）
  上年年报（2025-12-31）
  上年同期三季报（2025-09-30）
巨潮 PDF 中解析「扣除非经常性损益的净利润」累计值，闭合 TTM。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(r"C:\Users\投资部\Documents\deepseek-harness\default-workspace\_eng2\build\repo")
for p in (str(ROOT), str(ENGINE)):
    if p not in sys.path:
        sys.path.insert(0, p)

TARGETS = {
    "2026-09-30": {"is_q3": True, "report_year": 2026},
    "2025-12-31": {"is_q3": False, "report_year": 2025},
    "2025-09-30": {"is_q3": True, "report_year": 2025},
}


def _cninfo_pdfs(code: str) -> Dict[str, str]:
    """返回目标报告期 -> PDF URL；只保留 TARGETS 中的期。"""
    import collectors
    from constants import CNINFO_STATIC_BASE

    org_id = collectors._cninfo_org_id(code)
    if not org_id:
        return {}
    column = collectors._cninfo_column(code)
    plate = collectors._cninfo_plate(code)
    anns: List[Dict[str, Any]] = []
    page = 1
    while page <= 8:
        response = collectors._cninfo_post(
            "https://www.cninfo.com.cn/new/hisAnnouncement/query",
            data={
                "pageNum": page, "pageSize": 30, "column": column, "plate": plate,
                "stock": f"{code},{org_id}", "tabName": "fulltext",
                "category": "category_yjdbg_szsh;category_sjdbg_szsh;category_bndbg_szsh;category_ndbg_szsh;",
                "seDate": "",
            },
        )
        payload = response.json() if response.status_code == 200 else {}
        items = payload.get("announcements") or []
        if not items:
            break
        anns.extend(items)
        if not payload.get("hasMore", False):
            break
        page += 1
    best: Dict[str, tuple] = {}
    for ann in anns:
        title = ann.get("announcementTitle") or ""
        if not collectors._is_periodic_report_title(title):
            continue
        if any(word in title for word in ("摘要", "英文", "已取消")):
            continue
        period = collectors._period_from_title(title)
        if period not in TARGETS:
            continue
        amended = collectors._is_amended_title(title)
        url = CNINFO_STATIC_BASE + (ann.get("adjunctUrl") or "")
        if period not in best or (amended and not best[period][1]):
            best[period] = (url, amended)
    return {period: value[0] for period, value in best.items()}


def _parse_pdf(url: str, period: str) -> Optional[float]:
    import collectors

    pdf_bytes = collectors._download_pdf(url)
    if pdf_bytes is None:
        return None
    fd, path = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(fd, "wb") as handle:
        handle.write(pdf_bytes)
    raw_path = path + ".raw.txt"
    try:
        collectors._pdftotext_run(path, raw_path, "-raw", timeout=120)
        text = Path(raw_path).read_text(encoding="utf-8", errors="ignore")
        spec = TARGETS[period]
        return collectors._extract_deduct_profit_raw(
            text, is_q3=spec["is_q3"], report_year=spec["report_year"]
        )
    finally:
        for candidate in (raw_path, path):
            try:
                os.unlink(candidate)
            except OSError:
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cninfo_target_arbitration")
    parser.add_argument("--validation", default="reports/fin_validation_tdx_east/validation.json")
    parser.add_argument("--out-dir", default="reports/fin_validation_cninfo")
    args = parser.parse_args(argv)
    started = time.time()
    validation = json.loads(Path(args.validation).read_text(encoding="utf-8"))
    targets = [r for r in validation["rows"] if r.get("status") != "同源双查一致"]
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for index, row in enumerate(targets, 1):
        code = str(row["symbol"])[-6:]
        print(f"[{index}/{len(targets)}] {code} {row.get('name')} 取巨潮目标报告...", flush=True)
        urls = _cninfo_pdfs(code)
        values: Dict[str, Optional[float]] = {}
        for period in TARGETS:
            url = urls.get(period)
            values[period] = _parse_pdf(url, period) if url else None
        latest = values.get("2026-09-30")
        fy = values.get("2025-12-31")
        same = values.get("2025-09-30")
        cn_ttm = (latest + fy - same) if None not in (latest, fy, same) else None
        tdx_ttm = row.get("tdx_ttm")
        east_ttm = row.get("east_ttm")
        def rel(a, b):
            if a is None or b is None or max(abs(a), abs(b)) == 0:
                return None
            return abs(a - b) / max(abs(a), abs(b))
        votes = {"通达信": rel(cn_ttm, tdx_ttm), "东财": rel(cn_ttm, east_ttm)}
        support = [k for k, v in votes.items() if v is not None and v <= 0.001]
        results.append({
            "symbol": row["symbol"], "name": row.get("name"),
            "period_values": values, "cninfo_ttm": cn_ttm,
            "tdx_ttm": tdx_ttm, "east_ttm": east_ttm,
            "votes": votes, "support": support,
            "verdict": ("巨潮支持" + "/".join(support)) if support else "巨潮不可判",
        })
    (out / "arbitration.json").write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "targets": len(targets), "rows": results, "elapsed_s": round(time.time() - started, 1),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out / "arbitration.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["代码", "名称", "2026Q3累计", "2025年报累计", "2025Q3累计", "巨潮TTM", "TDX_TTM", "东财_TTM", "裁决"])
        for r in results:
            pv = r["period_values"]
            writer.writerow([r["symbol"], r["name"], pv.get("2026-09-30"), pv.get("2025-12-31"), pv.get("2025-09-30"), r["cninfo_ttm"], r["tdx_ttm"], r["east_ttm"], r["verdict"]])
    print(f"完成 {len(results)} 只 · {time.time()-started:.1f}s → {out}")
    for r in results:
        print(f"  {r['symbol']} {r['name']}：{r['verdict']} 巨潮TTM={r['cninfo_ttm']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
