#!/usr/bin/env python3
"""财务约束（通达信专业财务数据）+ 技术条件 AND。

财务条件按用户公式实现：
- CWTJ1：TTM 扣非净利润（FINONE 309）连续 3 个季度为正且环比上涨，
  本季为近 8 季最高；三个环比增幅满足 N1>=5、N2>=3、N3>=3、总和>=15；
- CWTJ3：单季扣非净利润（FINONE 233）最近 3 个季度同比上涨，N4>=10。

实现说明：用户公式中的 N1/N2/N3 是阈值变量；这里按“存在满足约束的阈值”等价判定：
    g1>=5 且 g2>=3 且 g3>=3 且 g1+g2+g3>=15
此判定不会擅自固定 N1/N2/N3 的具体值。

数据：data.tdx.com.cn/tdxfin/gpcwYYYYMMDD.zip（通达信专业财务数据），
解析用 pytdx.reader.HistoryFinancialReader；字段 col233=单季扣非，col309=近一年扣非（万元）。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASE_URL = "https://data.tdx.com.cn/tdxfin/"
# 最新报告期往前 8 个季度（足够 FINONE 309 的 0..7 和 233 的 0..6）
PERIODS: Tuple[str, ...] = (
    "20260930", "20260630", "20260331", "20251231",
    "20250930", "20250630", "20250331", "20241231", "20240930",
)


def _download_period(period: str, cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"gpcw{period}.dat"
    if target.exists() and target.stat().st_size > 100_000:
        return target
    url = f"{BASE_URL}gpcw{period}.zip"
    raw = urllib.request.urlopen(url, timeout=90).read()
    zf = zipfile.ZipFile(io.BytesIO(raw))
    names = [n for n in zf.namelist() if n.lower().endswith(".dat")]
    if not names:
        raise RuntimeError(f"{period} 压缩包内没有 .dat")
    target.write_bytes(zf.read(names[0]))
    return target


def load_periods(cache_dir: Path) -> Dict[str, Any]:
    from pytdx.reader import HistoryFinancialReader

    out: Dict[str, Any] = {}
    for period in PERIODS:
        path = _download_period(period, cache_dir)
        df = HistoryFinancialReader().get_df(str(path))
        df.index = df.index.astype(str).str.zfill(6)
        out[period] = df
        print(f"[财务] {period}: {len(df)} 行", flush=True)
    return out


def _value(periods: Dict[str, Any], code: str, field: str, offset: int) -> Optional[float]:
    if offset >= len(PERIODS):
        return None
    df = periods.get(PERIODS[offset])
    if df is None or code not in df.index:
        return None
    value = df.loc[code].get(field)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def compare_growth(cur: Optional[float], prev: Optional[float]) -> Dict[str, Any]:
    """负基数按两仓既定口径 R397：分母取 |prev|，结果为变化倍数。

    负基数不是收益率；标签：扭亏 / 亏损收窄 / 亏损扩大；仅 prev=0 / 缺失为不可定义。
    """
    if cur is None or prev is None:
        return {"state": "missing", "ratio": None, "pct": None, "tag": "缺失", "base_neg": False}
    if prev == 0:
        return {"state": "undefined", "ratio": None, "pct": None, "tag": "基期=0", "base_neg": False}
    ratio = (cur - prev) / abs(prev)
    base_neg = prev < 0
    tag = ""
    if base_neg:
        tag = "扭亏" if cur > 0 else ("亏损收窄" if cur > prev else "亏损扩大")
    return {"state": "ok", "ratio": ratio, "pct": ratio * 100.0, "tag": tag, "base_neg": base_neg}


def financial_flags(periods: Dict[str, Any], code: str) -> Dict[str, Any]:
    ttm = [_value(periods, code, "col309", i) for i in range(8)]
    single = [_value(periods, code, "col233", i) for i in range(7)]
    tags: List[str] = []

    # 财务条件1：TTM 扣非连续三季 >10000 万、环比上涨、本季为近 8 季最高
    cwtj1 = False
    g1 = g2 = g3 = None
    try:
        if all(v is not None for v in ttm[:4]):
            v0, v1, v2, v3 = ttm[:4]
            prior4 = ttm[4:8]
            g1d = compare_growth(v0, v1)
            g2d = compare_growth(v1, v2)
            g3d = compare_growth(v2, v3)
            g1, g2, g3 = g1d["pct"], g2d["pct"], g3d["pct"]
            if any(d["base_neg"] for d in (g1d, g2d, g3d)):
                tags.append("TTM负基数")
            if (all(v is not None for v in prior4)
                    and v0 > 10000 and v1 > 10000 and v2 > 10000
                    and v0 > max(prior4)
                    and g1 is not None and g2 is not None and g3 is not None):
                cwtj1 = g1 >= 5 and g2 >= 3 and g3 >= 3 and (g1 + g2 + g3) >= 15
    except (ZeroDivisionError, ValueError):
        cwtj1 = False

    # 财务条件2：最近 3 个单季扣非同比均 >=10%（FINONE 233）
    cwtj3 = False
    g4: List[Optional[float]] = []
    yoy_tags: List[str] = []
    try:
        for offset in (0, 1, 2):
            now = single[offset] if offset < len(single) else None
            old = _value(periods, code, "col233", offset + 4)
            gd = compare_growth(now, old)
            g4.append(gd["pct"])
            if gd["base_neg"]:
                yoy_tags.append(gd["tag"])
                if gd["tag"]:
                    tags.append(gd["tag"])
        cwtj3 = all(v is not None and v >= 10 for v in g4)
    except (ZeroDivisionError, ValueError):
        cwtj3 = False

    # 诊断用：TTM 同比（不参与 CWTJ 硬条件，避免把“单季同比”偷换成“TTM同比”）
    g_ttm: List[Optional[float]] = []
    for offset in (0, 1, 2):
        gd = compare_growth(ttm[offset] if offset < len(ttm) else None,
                            ttm[offset + 4] if offset + 4 < len(ttm) else None)
        g_ttm.append(gd["pct"])

    return {
        "CWTJ": bool(cwtj1 and cwtj3),
        "ttm": ttm,
        "single": single,
        "g1": g1, "g2": g2, "g3": g3,
        "g4": g4,
        "g_ttm": g_ttm,
        "tags": sorted(set(tags)),
        "yoy_tags": yoy_tags,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="tdx_financial_condition", description="财务条件 AND 技术条件")
    parser.add_argument("--tech-json", default="reports/scan_all_a_tdx_now/scan_condition.json")
    parser.add_argument("--cache", default="reports/tdx_financial_cache")
    parser.add_argument("--out-dir", default="reports/scan_all_a_tdx_financial")
    args = parser.parse_args(argv)
    started = time.time()
    periods = load_periods(Path(args.cache))
    tech = json.loads(Path(args.tech_json).read_text(encoding="utf-8"))
    hits = []
    total = 0
    for row in tech.get("hits", []):
        symbol = str(row.get("symbol", ""))
        code = symbol[-6:]
        flags = financial_flags(periods, code)
        total += 1
        if flags["CWTJ"]:
            row = dict(row)
            row["financial"] = {
                k: flags[k] for k in
                ("CWTJ", "g1", "g2", "g3", "g4", "g_ttm", "tags", "ttm", "single")
            }
            hits.append(row)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "tdx-local-bars + tdx-professional-financial",
        "condition": "技术条件1（三组任一）AND 扣非TTM环比 AND 单季扣非同比（合并为 CWTJ）",
        "technical_hits": total,
        "financial_passed": len(hits),
        "hits": hits,
        "elapsed_s": round(time.time() - started, 1),
        "note": "财务数据为通达信专业财务数据；负基数按 |前值| 计算变化倍数；N1/N2/N3 按存在满足约束的阈值判定；不构成投资建议。",
    }
    (out / "scan_condition.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out / "scan_condition.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["代码", "名称", "命中组", "CWTJ", "g1", "g2", "g3", "g4_1", "g4_2", "g4_3", "g_ttm_1", "g_ttm_2", "g_ttm_3", "标签"])
        for row in hits:
            fi = row.get("financial", {})
            g4 = fi.get("g4") or [None, None, None]
            gt = fi.get("g_ttm") or [None, None, None]
            w.writerow([row.get("symbol"), row.get("name"), "、".join(row["condition"]["matched_groups"]), fi.get("CWTJ"), fi.get("g1"), fi.get("g2"), fi.get("g3"), g4[0], g4[1], g4[2], gt[0], gt[1], gt[2], "、".join(fi.get("tags") or [])])
    lines = [
        "# 全 A：技术条件1 AND 财务条件（CWTJ）",
        "",
        f"- 技术命中：{total} 只",
        f"- 财务约束后：**{len(hits)} 只**",
        "",
        "| 代码 | 名称 | 命中组 | g1 | g2 | g3 | g4_1 | g4_2 | g4_3 |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in hits:
        fi = row.get("financial", {})
        g4 = fi.get("g4") or [None, None, None]
        lines.append(f"| {row.get('symbol')} | {row.get('name')} | {'、'.join(row['condition']['matched_groups'])} | {fi.get('g1')} | {fi.get('g2')} | {fi.get('g3')} | {g4[0]} | {g4[1]} | {g4[2]} |")
    lines += ["", "口径：技术三组任一 + CWTJ；CWTJ=财务条件1且财务条件2；单季同比用 g4，TTM同比仅诊断；负基数按 |前值|；不评分、不构成投资建议。"]
    (out / "scan_condition.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"技术命中 {total} · 财务通过 {len(hits)} · {time.time()-started:.1f}s → {out}")
    for row in hits[:40]:
        print(f"  {row.get('symbol')} {row.get('name')}：{'、'.join(row['condition']['matched_groups'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
