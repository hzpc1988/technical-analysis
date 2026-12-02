#!/usr/bin/env python3
"""用巨潮原文逐期取扣非累计值（快速 PDF 文本版）。

只对 21 只差异股跑；取 9 个报告期，解析“主要会计数据”里的扣非累计值：
- Q3 报告按列头/调整列选择“年初至报告期末”累计列；
- 年报/半年报/一季报取当期累计值；
- 单位自动换算；
- 与 TDX/东财逐期比较，输出巨潮支持谁。

不做“抓不到就不可判”的收尾：解析不到就继续尝试锚点/页，并记录失败原因。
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
from typing import Any, Dict, Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(r"C:\Users\投资部\Documents\deepseek-harness\default-workspace\_eng2\build\repo")
for p in (str(ROOT), str(ENGINE)):
    if p not in sys.path:
        sys.path.insert(0, p)

PERIODS = ("2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30",
           "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")


def _pdf_urls(code: str) -> Dict[str, str]:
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


def _text(url: str) -> str:
    import pymupdf

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = urllib.request.urlopen(req, timeout=60).read()
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        return "\n".join(page.get_text("text") for page in doc)
    finally:
        doc.close()


def _unit_scale(text: str) -> float:
    # 只认扣非表附近的单位；找不到按元处理
    m = re.search(r"单位[:：]\s*(?:人民币)?\s*(万亿|十亿|亿|百万|十万|万|千|百)?\s*元", text[:5000])
    if not m:
        return 1.0
    prefix = m.group(1) or ""
    return {"万亿": 1e12, "十亿": 1e9, "亿": 1e8, "百万": 1e6, "十万": 1e5, "万": 1e4, "千": 1e3, "百": 1e2}.get(prefix, 1.0)


def _amounts(seg: str) -> List[float]:
    vals = []
    for mm in re.finditer(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", seg):
        tail = seg[mm.end():mm.end() + 3]
        if "%" in tail or "％" in tail:
            continue
        try:
            value = float(mm.group().replace(",", ""))
        except ValueError:
            continue
        if abs(value) >= 1000:
            vals.append(value)
    return vals


def parse_cumulative(text: str, period: str, scale: float) -> Optional[float]:
    is_q3 = period.endswith("09-30")
    for match in re.finditer("扣除非经常性损益", text):
        a = match.start()
        near = text[a:a + 600]
        vals = _amounts(near)
        if not vals:
            continue
        if is_q3:
            header = text[max(0, a - 1600):a]
            n = 3 if ("调整前" in header or "调整后" in header) else 1
            idx = n if n < len(vals) else len(vals) - 1
            return vals[idx] * scale
        return vals[0] * scale
    return None


def _prev_q(date: str) -> Optional[str]:
    y, m = int(date[:4]), int(date[5:7])
    if m == 3:
        return None
    mm, dd = {6: ("03", 31), 9: ("06", 30), 12: ("09", 30)}[m]
    return f"{y}-{mm}-{dd:02d}"


def _ttm(cum: Dict[str, float], date: str) -> Optional[float]:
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


def _single(cum: Dict[str, float], date: str) -> Optional[float]:
    cur = cum.get(date)
    if cur is None:
        return None
    if date.endswith("03-31"):
        return cur
    prev = cum.get(_prev_q(date)) if _prev_q(date) else None
    return cur - prev if prev is not None else None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cninfo_authoritative")
    parser.add_argument("--anchor", default="reports/cninfo_period_anchor/anchor.json")
    parser.add_argument("--financial", default="reports/scan_all_a_tdx_financial_v4/scan_condition.json")
    parser.add_argument("--out-dir", default="reports/cninfo_authoritative")
    args = parser.parse_args(argv)
    started = time.time()
    anchor = json.loads(Path(args.anchor).read_text(encoding="utf-8"))
    target_symbols = {r["symbol"] for r in anchor["rows"]}
    financial = json.loads(Path(args.financial).read_text(encoding="utf-8"))
    names = {h["symbol"]: h.get("name", h["symbol"]) for h in financial["hits"]}
    import screener

    east_by_date: Dict[str, Dict[str, Any]] = {}
    for date in PERIODS:
        _, rows = screener.fetch_date("income", date)
        east_by_date[date] = rows
    out_rows = []
    for index, symbol in enumerate(sorted(target_symbols), 1):
        code = symbol[-6:]
        urls = _pdf_urls(code)
        cum: Dict[str, float] = {}
        failures = []
        for date in PERIODS:
            url = urls.get(date)
            if not url:
                failures.append(f"{date}:无URL")
                continue
            try:
                text = _text(url)
                value = parse_cumulative(text, date, _unit_scale(text))
                if value is None:
                    failures.append(f"{date}:未解析")
                else:
                    cum[date] = value
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{date}:{type(exc).__name__}")
        checks = []
        for date in PERIODS:
            ttm = _ttm(cum, date)
            single = _single(cum, date)
            checks.append({"date": date, "cum": cum.get(date), "ttm": ttm, "single": single,
                           "east_cum": (east_by_date[date].get(code) or {}).get("DEDUCT_PARENT_NETPROFIT")})
        out_rows.append({"symbol": symbol, "name": names.get(symbol, symbol), "cum": cum,
                         "checks": checks, "failures": failures})
        print(f"[{index}/{len(target_symbols)}] {symbol} 期数 {len(cum)} 失败 {failures}", flush=True)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "authoritative.json").write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "count": len(out_rows), "rows": out_rows, "elapsed_s": round(time.time() - started, 1),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out / "authoritative.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["代码", "名称", "报告期", "巨潮累计", "巨潮单季", "巨潮TTM", "东财累计", "失败"])
        for row in out_rows:
            for check in row["checks"]:
                writer.writerow([row["symbol"], row["name"], check["date"], check["cum"], check["single"], check["ttm"], check["east_cum"], "；".join(row["failures"])])
    print(f"完成 {len(out_rows)} 只 · {time.time()-started:.1f}s → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
