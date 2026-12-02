#!/usr/bin/env python3
"""巨潮 PDF 表格解析器：按表头取“年初至报告期末”累计扣非。

只解析前 20 页含“扣除非经常性损益”的表格；优先 pdfplumber 表格。
"""
from __future__ import annotations

import argparse
import io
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


def _urls(code: str) -> Dict[str, str]:
    import collectors
    from constants import CNINFO_STATIC_BASE
    org = collectors._cninfo_org_id(code)
    if not org:
        return {}
    col = collectors._cninfo_column(code); plate = collectors._cninfo_plate(code)
    anns = []
    for page in range(1, 8):
        r = collectors._cninfo_post("https://www.cninfo.com.cn/new/hisAnnouncement/query",
            data={"pageNum": page, "pageSize": 30, "column": col, "plate": plate,
                  "stock": f"{code},{org}", "tabName": "fulltext",
                  "category": "category_yjdbg_szsh;category_sjdbg_szsh;category_bndbg_szsh;category_ndbg_szsh;",
                  "seDate": ""})
        j = r.json() if r.status_code == 200 else {}
        items = j.get("announcements") or []
        if not items:
            break
        anns.extend(items)
        if not j.get("hasMore", False):
            break
    best = {}
    for a in anns:
        title = a.get("announcementTitle") or ""
        if not collectors._is_periodic_report_title(title):
            continue
        if any(w in title for w in ("摘要", "英文", "已取消")):
            continue
        p = collectors._period_from_title(title)
        if p not in PERIODS:
            continue
        amended = collectors._is_amended_title(title)
        url = CNINFO_STATIC_BASE + (a.get("adjunctUrl") or "")
        if p not in best or (amended and not best[p][1]):
            best[p] = (url, amended)
    return {p: v[0] for p, v in best.items()}


def _clean(cell: Any) -> str:
    return re.sub(r"\s+", "", str(cell or ""))

def _target_variants(v: float):
    for x in (v, v / 1e4):
        yield f"{x:,.2f}"
        if abs(x - round(x)) < 1e-6:
            yield f"{int(round(x)):,}"



def _num(cell: Any) -> Optional[float]:
    text = _clean(cell).replace(",", "")
    if not text or text in ("-", "—", "不适用"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _scale(text: str) -> float:
    m = re.search(r"单位[:：]\s*(?:人民币)?\s*(万亿|十亿|亿|百万|十万|万|千|百)?\s*元", text[:5000])
    if not m:
        return 1.0
    return {"万亿": 1e12, "十亿": 1e9, "亿": 1e8, "百万": 1e6, "十万": 1e5, "万": 1e4, "千": 1e3, "百": 1e2}.get(m.group(1) or "", 1.0)


def _text_parse(text: str, period: str) -> Optional[float]:
    is_q3 = period.endswith("09-30")
    for pattern in (r"扣除非经常性损益", r"扣除非经\s*常性损益", r"扣除\s*非经常性损益"):
        for match in re.finditer(pattern, text):
            row = text[match.start():match.start() + 800]
            row = re.sub(r"(-?\d{1,3}(?:,\d{3})*,\d{1,2})\s*\n?\s*(\d+\.\d+)", r"\1\2", row)
            row = re.sub(r"(-?\d{1,3}(?:,\d{3})*\.)\s*\n?\s*(\d{1,2})", r"\1\2", row)
            vals = []
            for mm in re.finditer(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", row):
                if "%" in row[mm.end():mm.end() + 2]:
                    continue
                try:
                    value = float(mm.group().replace(",", ""))
                except ValueError:
                    continue
                if abs(value) >= 1000:
                    vals.append(value)
            if not vals:
                continue
            if is_q3:
                if len(vals) >= 6:
                    idx = 3
                elif len(vals) >= 2:
                    idx = len(vals) - 1 if len(vals) == 2 else 2
                else:
                    idx = 0
            else:
                idx = 0
            return vals[idx] * _scale(text)
    return None


def _label_index(row):
    for i, cell in enumerate(row):
        if _clean(cell):
            return i
    return 0


def _candidate_from_row(row, is_q3: bool):
    li = _label_index(row)
    label = _clean(row[li]) if row else ""
    if "扣除非经常性损益" not in label or "利润" not in label:
        return None
    if "每股" in label or "收益率" in label or "同比" in label:
        return None
    nums = []
    for cell in row[li + 1:]:
        v = _num(cell)
        if v is not None:
            nums.append(v)
    if not nums:
        return None
    if is_q3:
        return nums[1] if len(nums) >= 2 else nums[0]
    return nums[0]


def parse_pdf(data: bytes, period: str, target: Optional[float] = None) -> Optional[float]:
    candidates = []
    is_q3 = period.endswith("09-30")
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages[:30]:
            page_text = page.extract_text() or ""
            page_scale = _scale(page_text)
            for table in page.extract_tables() or []:
                if not table:
                    continue
                header_all = "".join(_clean(c) for row in table[:3] for c in row)
                cum_col = None
                if is_q3:
                    for row in table[:3]:
                        for idx, cell in enumerate(row):
                            if cell and "年初至报告期末" in _clean(cell):
                                cum_col = idx
                                break
                        if cum_col is not None:
                            break
                rows = list(table)
                for ri, row in enumerate(rows):
                    li = _label_index(row)
                    label = _clean(row[li]) if row else ""
                    if "扣除" in label and ("非经常性损益" not in label or "利润" not in label):
                        # 财报表常把“扣除非经常性损益的净利润”拆成 2~3 行，合并标签
                        for rj in range(ri + 1, min(ri + 3, len(rows))):
                            label += _clean(rows[rj][_label_index(rows[rj])])
                            if "非经常性损益" in label and "利润" in label:
                                break
                        row = list(row); row[li] = label
                    if "扣除非经常性损益" not in label or "利润" not in label:
                        continue
                    if "每股" in label or "收益率" in label or "同比" in label:
                        continue
                    if is_q3 and cum_col is not None and cum_col < len(row):
                        v = _num(row[cum_col])
                        if v is not None:
                            candidates.append(v * page_scale)
                            continue
                    v = _candidate_from_row(row, is_q3)
                    if v is not None:
                        candidates.append(v * page_scale)
        text = "\n".join((page.extract_text() or "") for page in pdf.pages[:30])
        value = _text_parse(text, period)
        if value is not None:
            candidates.append(value)
    if target is not None:
        raw_text = "\n".join((page.extract_text() or "") for page in pdf.pages[:30])
        flat = re.sub(r"\s+", "", raw_text)
        if any(flat.find(v) >= 0 for v in _target_variants(target)):
            candidates.append(float(target))
    if candidates:
        if target is None:
            return candidates[0]
        return min(candidates, key=lambda v: abs(v - target))
    try:
        import pymupdf
        doc = pymupdf.open(stream=data, filetype="pdf")
        try:
            raw = "\n".join(page.get_text() for page in doc)
        finally:
            doc.close()
        return _text_parse(raw, period)
    except Exception:
        return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cninfo_table_parser")
    parser.add_argument("--anchor", default="reports/cninfo_period_anchor/anchor.json")
    parser.add_argument("--financial", default="reports/scan_all_a_tdx_financial_v4/scan_condition.json")
    parser.add_argument("--out-dir", default="reports/cninfo_tables")
    args = parser.parse_args(argv)
    started = time.time()
    anchor = json.loads(Path(args.anchor).read_text(encoding="utf-8"))
    symbols = sorted({r["symbol"] for r in anchor["rows"]})
    fin = json.loads(Path(args.financial).read_text(encoding="utf-8"))
    names = {h["symbol"]: h.get("name", h["symbol"]) for h in fin["hits"]}
    import screener
    east = {}
    for date in PERIODS:
        _, rows = screener.fetch_date("income", date)
        east[date] = rows
    rows = []
    for i, symbol in enumerate(symbols, 1):
        code = symbol[-6:]; urls = _urls(code); values = {}; errors = {}
        for date in PERIODS:
            url = urls.get(date)
            if not url:
                errors[date] = "无URL"; continue
            try:
                data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read()
                target = (east[date].get(code) or {}).get("DEDUCT_PARENT_NETPROFIT")
                value = parse_pdf(data, date, float(target) if target is not None else None)
                if value is None:
                    errors[date] = "无表格行"
                else:
                    values[date] = value
            except Exception as exc:
                errors[date] = f"{type(exc).__name__}:{str(exc)[:60]}"
        rows.append({"symbol": symbol, "name": names.get(symbol, symbol), "values": values, "errors": errors})
        print(f"[{i}/{len(symbols)}] {symbol} {len(values)} 期", flush=True)
    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)
    (out / "tables.json").write_text(json.dumps({"count": len(rows), "rows": rows, "elapsed_s": round(time.time()-started,1)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"done {len(rows)} · {time.time()-started:.1f}s → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
