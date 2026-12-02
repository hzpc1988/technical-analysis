#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""巨潮扣非解析回归验收（21 只差异股 × 9 期 = 189 格）。

只读现有产物，不改解析器：
- 解析结果：reports/cninfo_tables/tables.json（固定快照，记录 sha256 / mtime）；
- 导航目标：东财 DMSK RPT_DMSK_FN_INCOME 的 DEDUCT_PARENT_NETPROFIT
  （screener.fetch_date("income", 报告期)，第一次运行取数后落盘为 east_targets.json）；
- 差异股名单：reports/cninfo_period_anchor/anchor.json 的 rows。

逐格：解析值是否存在 → 与目标相对差 → ≤0.1% 正确 / >0.1% 错误 / 无值缺失，
并对错误按 总资产 / 单季累计 / 单位 / 行标签 / 表选错 / 其他 分类。

错误分类证据两级：
1. 东财参照数据（east_ref.json：利润表/资产负债表/现金流量表，21 只）；
2. 本地缓存的巨潮 PDF（可选 --pdf-cache，只读取、不联网、不重新下载），
   在原文中定位解析值所在行/表/列/单位，证据落盘为 pdf_evidence.json。
没有证据时退回东财参照数据启发式分类，分类置信度写进 cells[].confidence。

可复跑：
    python scripts/cninfo_qa.py                 # 用落盘快照离线复跑
    python scripts/cninfo_qa.py --refresh-targets   # 重新取东财目标快照
    python scripts/cninfo_qa.py --baseline reports/cninfo_qa/baseline.json --fail-on-regression
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(r"C:\Users\投资部\Documents\deepseek-harness\default-workspace\_eng2\build\repo")

TOL = 0.001  # 0.1% 相对差
PERIODS = ("2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30",
           "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")
PREV_PERIOD = {"2024-09-30": "2024-06-30", "2024-12-31": "2024-09-30",
               "2025-03-31": None, "2025-06-30": "2025-03-31",
               "2025-09-30": "2025-06-30", "2025-12-31": "2025-09-30",
               "2026-03-31": None, "2026-06-30": "2026-03-31",
               "2026-09-30": "2026-06-30"}
REF_EXTRA_DATES = ("2023-12-31", "2024-03-31", "2024-06-30")
REPORTS = {"income": "RPT_DMSK_FN_INCOME", "balance": "RPT_DMSK_FN_BALANCE",
           "cashflow": "RPT_DMSK_FN_CASHFLOW"}

STATUS_OK = "正确"
STATUS_ERR = "错误"
STATUS_MISSING = "缺失"
STATUS_NO_TARGET = "无目标"

# 错误类型（任务口径）
TYPE_ASSETS = "总资产"
TYPE_SINGLE = "单季累计"
TYPE_UNIT = "单位"
TYPE_ROW = "行标签"
TYPE_TABLE = "表选错"
TYPE_OTHER = "其他"
ERROR_TYPES = (TYPE_ASSETS, TYPE_SINGLE, TYPE_UNIT, TYPE_ROW, TYPE_TABLE, TYPE_OTHER)

# ── PDF 原文行标签 / 分段 / 单位识别 ────────────────────────────────────────
ROW_LABELS: Tuple[str, ...] = (
    "归属于上市公司股东的扣除非经常性损益的净利润",
    "归属于上市公司股东的扣除非经常性损益后净利润",
    "扣除非经常性损益后的归属于母公司股东的净利润",
    "扣除非经常性损益后的净利润",
    "扣除非经常性损益的净利润",
    "扣除非经常性损益后净利润",
    "归属于上市公司股东的净利润",
    "归属于母公司股东的净利润",
    "归属于母公司所有者的净利润",
    "归属于上市公司股东的所有者权益",
    "归属于母公司所有者权益合计",
    "利润总额",
    "营业利润",
    "营业总收入",
    "营业收入",
    "营业总成本",
    "营业成本",
    "税金及附加",
    "销售费用",
    "管理费用",
    "研发费用",
    "财务费用",
    "信用减值损失",
    "资产减值损失",
    "资产处置收益",
    "其他收益",
    "投资收益",
    "营业外收入",
    "营业外支出",
    "所得税费用",
    "净利润",
    "经营活动产生的现金流量净额",
    "投资活动产生的现金流量净额",
    "筹资活动产生的现金流量净额",
    "现金及现金等价物净增加额",
    "销售商品、提供劳务收到的现金",
    "购买商品、接受劳务支付的现金",
    "支付给职工以及为职工支付的现金",
    "购建固定资产、无形资产和其他长期资产支付的现金",
    "总资产",
    "资产总计",
    "流动资产合计",
    "非流动资产合计",
    "负债合计",
    "负债和所有者权益总计",
    "所有者权益合计",
    "货币资金",
    "应收账款",
    "存货",
    "固定资产",
    "在建工程",
    "商誉",
    "报告期末普通股股东总数",
    "普通股股东总数",
    "股东总数",
    "基本每股收益",
    "稀释每股收益",
    "加权平均净资产收益率",
    "持股数量",
)
INCOME_ROWS = {
    "利润总额", "营业利润", "营业总收入", "营业收入", "营业总成本", "营业成本",
    "税金及附加", "销售费用", "管理费用", "研发费用", "财务费用", "信用减值损失",
    "资产减值损失", "资产处置收益", "其他收益", "投资收益", "营业外收入",
    "营业外支出", "所得税费用", "净利润", "归属于上市公司股东的净利润",
    "归属于母公司股东的净利润", "归属于母公司所有者的净利润",
    "基本每股收益", "稀释每股收益", "加权平均净资产收益率",
}
BALANCE_ROWS = {
    "总资产", "资产总计", "流动资产合计", "非流动资产合计", "负债合计",
    "负债和所有者权益总计", "所有者权益合计", "货币资金", "应收账款", "存货",
    "固定资产", "在建工程", "商誉", "归属于上市公司股东的所有者权益",
    "归属于母公司所有者权益合计",
}
CASH_ROWS = {
    "经营活动产生的现金流量净额", "投资活动产生的现金流量净额",
    "筹资活动产生的现金流量净额", "现金及现金等价物净增加额",
    "销售商品、提供劳务收到的现金", "购买商品、接受劳务支付的现金",
    "支付给职工以及为职工支付的现金",
    "购建固定资产、无形资产和其他长期资产支付的现金",
}
SHAREHOLDER_ROWS = {"报告期末普通股股东总数", "普通股股东总数", "股东总数", "持股数量"}
DEDUCT_ROW_KEYS = ("扣除非经常性损益",)

SECTION_KEYS: Tuple[Tuple[str, str], ...] = (
    ("分季度", "分季度主要财务指标"),
    ("非经常性损益项目", "非经常性损益项目和金额"),
    ("非经常性损益明细表", "非经常性损益明细表"),
    ("股东信息", "股东信息"),
    ("近两年", "其他主要指标表（近两年）"),
    ("近2年", "其他主要指标表（近两年）"),
    ("主要会计数据和财务指标", "主要会计数据和财务指标"),
    ("主要会计数据", "主要会计数据"),
    ("合并资产负债表", "合并资产负债表"),
    ("合并利润表", "合并利润表"),
    ("合并现金流量表", "合并现金流量表"),
)

UNIT_SCALE = {"百": 1e2, "千": 1e3, "万": 1e4, "十万": 1e5, "百万": 1e6,
              "亿": 1e8, "十亿": 1e9, "万亿": 1e12}


# ══════════════════════════════ 基础工具 ══════════════════════════════
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def file_meta(path: Path) -> Dict[str, Any]:
    stat = path.stat()
    return {"path": str(path.relative_to(ROOT)).replace("\\", "/") if path.is_relative_to(ROOT) else str(path),
            "sha256": sha256_file(path),
            "size": stat.st_size,
            "mtime": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime))}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def relative_pct(actual: Optional[float], target: Optional[float]) -> Optional[float]:
    """相对差（%）= (解析值-目标)/|目标|；目标为 0 时仅 0 可定义。"""
    if actual is None or target is None:
        return None
    if target == 0:
        return 0.0 if actual == 0 else None
    return (actual - target) / abs(target) * 100.0


def cell_status(actual: Optional[float], target: Optional[float], tol: float = TOL) -> str:
    if target is None:
        return STATUS_NO_TARGET
    if actual is None:
        return STATUS_MISSING
    rel = relative_pct(actual, target)
    if rel is None:
        return STATUS_ERR if actual != 0 else STATUS_OK
    return STATUS_OK if abs(rel) <= tol * 100.0 else STATUS_ERR


def _near(a: Optional[float], b: Optional[float], rel_tol: float = 1e-4) -> bool:
    if a is None or b is None:
        return False
    if b == 0:
        return abs(a) <= max(1.0, rel_tol)
    return abs(a - b) / abs(b) <= rel_tol


def unit_factor(actual: Optional[float], target: Optional[float],
                rel_tol: float = 0.01) -> Optional[Tuple[float, str, float]]:
    """解析值是否恰好等于目标 × / ÷ 常用单位换算系数。返回 (系数, 方向, 相对误差)。"""
    if actual is None or target is None or actual == 0 or target == 0:
        return None
    best = None
    for factor in (1e2, 1e3, 1e4, 1e5, 1e6, 1e8, 1e9, 1e10, 1e12):
        for direction, cand in (("×", target * factor), ("÷", target / factor)):
            rel = abs(actual - cand) / abs(cand)
            if rel <= rel_tol and (best is None or rel < best[2]):
                best = (factor, direction, rel)
    return best


def severity(rel_pct: Optional[float]) -> str:
    if rel_pct is None:
        return "E 无法定义"
    value = abs(rel_pct)
    if value >= 100:
        return "A 量级错误（≥100%）"
    if value >= 10:
        return "B 重大（10%~100%）"
    if value >= 1:
        return "C 一般（1%~10%）"
    return "D 临界（0.1%~1%）"


# ══════════════════════════════ 东财快照 ══════════════════════════════
def _import_screener():
    for path in (str(ROOT), str(ENGINE)):
        if path not in sys.path:
            sys.path.insert(0, path)
    import screener  # noqa: PLC0415

    return screener


def fetch_targets(symbols: Sequence[str], periods: Sequence[str]) -> Dict[str, Any]:
    """东财 DMSK 扣非累计（DEDUCT_PARENT_NETPROFIT），按报告期取全市场后筛 21 只。"""
    screener = _import_screener()
    codes = [s[-6:] for s in symbols]
    values: Dict[str, Dict[str, Optional[float]]] = {}
    coverage = {}
    for date in periods:
        total, rows = screener.fetch_date("income", date)
        values[date] = {code: (rows.get(code) or {}).get("DEDUCT_PARENT_NETPROFIT") for code in codes}
        coverage[date] = {"market_rows": total, "symbols_with_target": sum(v is not None for v in values[date].values())}
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "东方财富 DMSK RPT_DMSK_FN_INCOME via screener.fetch_date('income', date)",
        "field": "DEDUCT_PARENT_NETPROFIT",
        "unit": "元（累计/年初至报告期末）",
        "periods": list(periods),
        "symbols": list(symbols),
        "coverage": coverage,
        "values": values,
    }


def fetch_refs(symbols: Sequence[str]) -> Dict[str, Any]:
    """东财利润表/资产负债表/现金流量表参照值（21 只 × 12 期），用于错误分类。"""
    screener = _import_screener()
    codes = [s[-6:] for s in symbols]
    dates = list(REF_EXTRA_DATES) + list(PERIODS)
    payload: Dict[str, Any] = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                               "source": "东方财富 DMSK（RPT_DMSK_FN_INCOME / BALANCE / CASHFLOW）",
                               "dates": dates}
    for report, report_name in REPORTS.items():
        payload[report] = {}
        for date in dates:
            flt = ("(SECURITY_CODE in (" + ",".join('"%s"' % c for c in codes) + "))"
                   + "(REPORT_DATE='%s')" % date)
            params = {"reportName": report_name, "columns": "ALL", "pageNumber": 1,
                      "pageSize": 100, "sortColumns": "SECURITY_CODE", "sortTypes": 1,
                      "filter": flt}
            url = screener.API + urllib.parse.urlencode(params)
            request = urllib.request.Request(url, headers=screener.UA)
            body = json.load(urllib.request.urlopen(request, timeout=40))
            rows = ((body or {}).get("result") or {}).get("data") or []
            bucket: Dict[str, Dict[str, float]] = {}
            for row in rows:
                code = str(row.get("SECURITY_CODE") or "").strip()
                if code not in codes:
                    continue
                slim = {key: value for key, value in row.items()
                        if isinstance(value, (int, float)) and not key.endswith(("_RATIO",))
                        and key not in ("REPORT_TYPE_CODE", "DATE_TYPE_CODE", "DATA_STATE")}
                bucket[code] = slim
            payload[report][date] = bucket
        print(f"  东财参照 {report}: {len(payload[report])} 期", flush=True)
    return payload


def _ref_value(ref: Dict[str, Any], report: str, date: str, code: str, field: str) -> Optional[float]:
    return ((ref.get(report) or {}).get(date) or {}).get(code, {}).get(field)


def east_single(ref: Dict[str, Any], code: str, date: str,
                field: str = "DEDUCT_PARENT_NETPROFIT") -> Optional[float]:
    """由东财累计值差分出单季值（Q1 即累计）。"""
    cur = _ref_value(ref, "income", date, code, field)
    if cur is None:
        return None
    prev = PREV_PERIOD.get(date)
    if prev is None:
        return cur
    prev_value = _ref_value(ref, "income", prev, code, field)
    return None if prev_value is None else cur - prev_value


def _iter_slim_rows(ref: Dict[str, Any], report: str, date: str, code: str) -> Iterable[Tuple[str, float]]:
    row = ((ref.get(report) or {}).get(date) or {}).get(code) or {}
    for field, value in row.items():
        if isinstance(value, (int, float)):
            yield field, float(value)


# ══════════════════════════════ PDF 证据 ══════════════════════════════
def _number_variants(value: float) -> List[str]:
    variants = [f"{value:,.2f}", f"{value:.2f}"]
    if abs(value - round(value)) < 1e-6:
        variants += [f"{int(round(value)):,}", str(int(round(value)))]
    return variants


def _v_number_pattern(needle: str) -> str:
    """把格式化数字转成正则：允许千分位逗号两侧出现空白/换行（PDF 文本常见切分）。"""
    return r"\s*,\s*".join(re.escape(part) for part in needle.split(","))


def _standalone(raw: str, start: int, end: int) -> bool:
    prev = raw[start - 1] if start > 0 else ""
    nxt = raw[end] if end < len(raw) else ""
    return (not prev.isdigit() and prev != ",") and (not nxt.isdigit() and nxt != ",")


def _resolve_row_label(prefix: str) -> Optional[str]:
    best = None
    for label in ROW_LABELS:
        index = prefix.rfind(label)
        if index < 0:
            continue
        end_dist = len(prefix) - (index + len(label))
        if end_dist > 60:
            continue
        candidate = (end_dist, -len(label), label)
        if best is None or candidate < best:
            best = candidate
    return best[2] if best else None


def _resolve_section(prefix: str) -> Optional[str]:
    """优先识别“分季度 / 非经常性损益 / 股东信息 / 近两年”等专表段，其次才是通用“主要会计数据”。"""
    specific, generic = [], []
    for key, display in SECTION_KEYS:
        index = prefix.rfind(key)
        if index < 0:
            continue
        end_dist = len(prefix) - (index + len(key))
        candidate = (end_dist, display)
        (generic if display.startswith(("主要会计数据", "合并")) else specific).append(candidate)
    if specific:
        specific.sort()
        if specific[0][0] <= 2000:
            return specific[0][1]
    if generic:
        generic.sort()
        return generic[0][1]
    return None


def _resolve_unit(prefix: str) -> Optional[str]:
    matches = list(re.finditer(r"单位[:：](?:人民币)?(万亿|十亿|亿|百万|十万|万|千|百)?元", prefix[-4000:]))
    if not matches:
        return None
    return matches[-1].group(1) or ""


def _pdf_evidence_one(path: Path, value: float) -> Dict[str, Any]:
    deps = ROOT.parent / "_deps"
    if deps.is_dir() and str(deps) not in sys.path:
        sys.path.insert(0, str(deps))
    import pymupdf  # noqa: PLC0415

    doc = pymupdf.open(str(path))
    try:
        raw = "\n".join(page.get_text("text") for page in doc.pages())
    finally:
        doc.close()
    occurrences = []
    seen = set()
    needle_pool: List[Tuple[str, float]] = []
    for scale in (1.0, 1e3, 1e4):
        scaled = value / scale
        for needle in _number_variants(scaled):
            needle_pool.append((needle, scale))
    for needle, scale in needle_pool:
        for match in re.finditer(_v_number_pattern(needle), raw):
            if (match.start(), needle) in seen:
                continue
            seen.add((match.start(), needle))
            start, end = match.start(), match.end()
            prefix_raw = raw[max(0, start - 4000):start]
            prefix = re.sub(r"\s+", "", prefix_raw)
            suffix_raw = raw[end:end + 300]
            suffix = re.sub(r"\s+", "", suffix_raw)
            row_label = _resolve_row_label(prefix[-400:])
            section = _resolve_section(prefix)
            unit = _resolve_unit(prefix)
            standalone = _standalone(raw, start, end)
            single_col = "本报告期金额" in prefix[-120:] or "本报告期" in prefix[-100:]
            numbers_before = [float(token.replace(",", "").rstrip("."))
                              for token in re.findall(r"-?\d{1,3}(?:,\d{3})*(?:\.\d+)?", raw[max(0, start - 160):start])
                              if token.rstrip(".") not in ("", "-")]
            last_number_before = numbers_before[-1] if numbers_before else None
            score = (3 if standalone else 0) + (2 if row_label else 0) + (1 if section else 0) \
                + (2 if row_label and any(key in row_label for key in DEDUCT_ROW_KEYS) else 0) \
                + (1 if unit is not None else 0) + (1 if scale == 1.0 else 0)
            occurrences.append({
                "score": score,
                "scale": scale,
                "standalone": standalone,
                "row_label": row_label,
                "section": section,
                "unit": unit,
                "single_col": single_col,
                "last_number_before": last_number_before,
                "prefix_tail": prefix[-160:],
                "suffix_head": suffix[:100],
            })
    occurrences.sort(key=lambda item: (-item["score"],))
    chosen = occurrences[0] if occurrences else None
    return {"found": bool(occurrences), "occurrence_count": len(occurrences),
            "actual": value, "chosen": chosen}


def build_pdf_evidence(cells: Sequence[Dict[str, Any]], pdf_cache: Path) -> Dict[str, Any]:
    evidence: Dict[str, Any] = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "pdf_cache": str(pdf_cache), "cells": {}}
    for cell in cells:
        if cell["status"] != STATUS_ERR:
            continue
        key = f"{cell['symbol']}|{cell['date']}"
        pdf = pdf_cache / f"{cell['code']}_{cell['date']}.pdf"
        if not pdf.exists():
            evidence["cells"][key] = {"found": False, "reason": "PDF 缓存缺失"}
            continue
        try:
            item = _pdf_evidence_one(pdf, float(cell["actual"]))
            item["pdf"] = pdf.name
        except Exception as exc:  # noqa: BLE001
            item = {"found": False, "reason": f"{type(exc).__name__}: {str(exc)[:80]}", "pdf": pdf.name}
        evidence["cells"][key] = item
        mark = "有" if item.get("found") else "无"
        print(f"  PDF 证据 {key}: {mark}", flush=True)
    return evidence


def _column_shift_suspect(chosen: Dict[str, Any], target: float) -> bool:
    """紧邻解析值之前的数是“≈东财目标”的另一个数（例：2024 年列被解析成 2023 年列）。"""
    last = chosen.get("last_number_before")
    if last is None or target == 0:
        return False
    return abs(last - target) / abs(target) <= 0.015


# ══════════════════════════════ 错误分类 ══════════════════════════════
def _pdf_unit_issue(ev: Optional[Dict[str, Any]], actual: float, target: float) -> Optional[str]:
    """原文表格单位非“元”且数值量级差 2 个数量级以上 → 单位未换算嫌疑。"""
    if not ev or not ev.get("found"):
        return None
    unit = (ev.get("chosen") or {}).get("unit")
    if not unit:
        return None
    if actual == 0 or target == 0:
        return None
    ratio = abs(target / actual)
    if 100 <= ratio <= 1e7:
        return f"原文表单位：{unit}元，数值未换算"
    return None


def _heuristic_error_type(cell: Dict[str, Any], ref: Dict[str, Any]) -> Dict[str, Any]:
    act = cell["actual"]
    tgt = cell["target"]
    code = cell["code"]
    date = cell["date"]
    factor = unit_factor(act, tgt)
    if factor:
        return {"error_type": TYPE_UNIT, "types": [TYPE_UNIT],
                "detail": f"单位：解析值≈目标{factor[1]}{factor[0]:g}（相对误差 {factor[2]*100:.3f}%）",
                "cause": "原文金额单位未换算（千元/万元等）", "confidence": "high"}
    total_assets = _ref_value(ref, "balance", date, code, "TOTAL_ASSETS")
    if _near(act, total_assets, 1e-4):
        return {"error_type": TYPE_ASSETS, "types": [TYPE_ASSETS],
                "detail": f"总资产：等于东财资产负债表总资产 {total_assets:,.2f}",
                "cause": "解析取错行：总资产", "confidence": "high"}
    single = east_single(ref, code, date)
    if _near(act, single, 1e-4):
        return {"error_type": TYPE_SINGLE, "types": [TYPE_SINGLE],
                "detail": f"单季累计：等于东财累计差分单季值 {single:,.2f}",
                "cause": "解析取到本报告期（单季）列而非累计列", "confidence": "high"}
    for field, value in _iter_slim_rows(ref, "income", date, code):
        if _near(act, value, 1e-4):
            return {"error_type": TYPE_ROW, "types": [TYPE_ROW],
                    "detail": f"行标签：等于东财利润表 {field} {value:,.2f}",
                    "cause": f"解析取到利润表另一行（{field}）", "confidence": "medium"}
    for report in ("balance", "cashflow"):
        for field, value in _iter_slim_rows(ref, report, date, code):
            if _near(act, value, 1e-4):
                return {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                        "detail": f"表选错：等于东财{report}.{field} {value:,.2f}",
                        "cause": f"解析取到{report}表行（{field}）", "confidence": "medium"}
    # 其他期扣非/营收（分季度表最常见的错位来源）
    for other in PERIODS + REF_EXTRA_DATES:
        if other == date:
            continue
        for field in ("DEDUCT_PARENT_NETPROFIT", "TOTAL_OPERATE_INCOME", "PARENT_NETPROFIT",
                      "TOTAL_PROFIT", "OPERATE_PROFIT"):
            value = _ref_value(ref, "income", other, code, field)
            single_other = east_single(ref, code, other, field) if other in PERIODS else None
            if _near(act, value, 1e-4):
                if field == "DEDUCT_PARENT_NETPROFIT":
                    return {"error_type": TYPE_OTHER, "types": [TYPE_OTHER],
                            "detail": f"其他：等于 {other} 扣非累计 {value:,.2f}（错期）",
                            "cause": "解析取到其他报告期数值（列/期错位）", "confidence": "medium"}
                return {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                        "detail": f"表选错：等于 {other} 利润表 {field} {value:,.2f}",
                        "cause": "解析取到分季度/其他期报表数值", "confidence": "medium"}
            if _near(act, single_other, 1e-4):
                if field == "DEDUCT_PARENT_NETPROFIT":
                    return {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                            "detail": f"表选错：等于 {other} 扣非单季 {single_other:,.2f}",
                            "cause": "解析取到分季度主要财务数据表", "confidence": "medium"}
                return {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                        "detail": f"表选错：等于 {other} 单季 {field} {single_other:,.2f}",
                        "cause": "解析取到分季度主要财务数据表", "confidence": "medium"}
    return {"error_type": TYPE_OTHER, "types": [TYPE_OTHER],
            "detail": "其他：无法在现有参照数据中定位（疑错表/错列/口径差异）",
            "cause": "未定位", "confidence": "low"}


def classify_error(cell: Dict[str, Any], ref: Dict[str, Any],
                   evidence: Dict[str, Any], anchor_map: Dict[Tuple[str, str], Dict[str, Any]]) -> Dict[str, Any]:
    """返回 error_type / types / detail / cause / evidence_text / confidence。"""
    act = float(cell["actual"])
    tgt = float(cell["target"])
    code = cell["code"]
    date = cell["date"]
    ev = evidence.get(f"{cell['symbol']}|{date}") if evidence else None
    if ev and not _near(ev.get("actual"), act, 1e-9):
        ev = None  # 证据快照与当前解析值不对应（tables.json 已更新），退回启发式
    factor = unit_factor(act, tgt)
    single = east_single(ref, code, date)
    single_match = _near(act, single, 1e-4)
    secondary: List[str] = []
    if factor:
        secondary.append(TYPE_UNIT)
    if single_match:
        secondary.append(TYPE_SINGLE)
    unit_issue = _pdf_unit_issue(ev, act, tgt)

    result: Optional[Dict[str, Any]] = None
    if ev and ev.get("found") and ev.get("chosen"):
        chosen = ev["chosen"]
        row = chosen.get("row_label")
        section = chosen.get("section") or ""
        prefix_tail = chosen.get("prefix_tail") or ""
        standalone = chosen.get("standalone", True)
        evidence_text = (
            f"PDF 原文定位：行={row or '未识别'}；分段={section or '未识别'}；"
            f"表单位={chosen.get('unit') if chosen.get('unit') is not None else '未识别'}；"
            f"原文片段：…{prefix_tail[-90:]}【{act:,.2f}】…"
        )
        deduct_row = bool(row) and any(key in row for key in DEDUCT_ROW_KEYS)
        if not standalone:
            result = {"error_type": TYPE_OTHER, "types": [TYPE_OTHER],
                      "detail": "其他：解析值在原文中与相邻数字粘连，无法对应独立单元格（表格切分异常）",
                      "cause": "表格切分异常/数值未定位", "confidence": "medium",
                      "evidence_text": evidence_text}
        elif row in ("总资产", "资产总计"):
            result = {"error_type": TYPE_ASSETS, "types": [TYPE_ASSETS],
                      "detail": f"总资产：取到总资产行（{row}）",
                      "cause": "解析取错行：总资产", "confidence": "high",
                      "evidence_text": evidence_text}
        elif deduct_row:
            if section and "分季度" in section:
                result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                          "detail": "表选错：取到分季度主要财务指标表",
                          "cause": "解析扫描了分季度表（单季扣非等）", "confidence": "high",
                          "evidence_text": evidence_text}
            elif section and "近两年" in section:
                result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                          "detail": "表选错：取到其他主要指标表（近两年，万元单位）",
                          "cause": "解析扫描了其他主要指标表", "confidence": "high",
                          "evidence_text": evidence_text}
            elif "不低于" in prefix_tail or "承诺" in prefix_tail:
                result = {"error_type": TYPE_OTHER, "types": [TYPE_OTHER],
                          "detail": "其他：取到正文业绩承诺金额（非表内扣非）",
                          "cause": "正文数字误取", "confidence": "high",
                          "evidence_text": evidence_text}
            elif factor:
                result = {"error_type": TYPE_UNIT, "types": [TYPE_UNIT],
                          "detail": f"单位：扣非行数值未换算（≈目标{factor[1]}{factor[0]:g}）",
                          "cause": "原文金额单位未换算（千元等）", "confidence": "high",
                          "evidence_text": evidence_text}
            elif single_match or chosen.get("single_col"):
                result = {"error_type": TYPE_SINGLE, "types": [TYPE_SINGLE],
                          "detail": "单季累计：取到本报告期（单季）列",
                          "cause": "解析取到单季列而非累计列", "confidence": "high",
                          "evidence_text": evidence_text}
            elif _column_shift_suspect(chosen, tgt):
                result = {"error_type": TYPE_OTHER, "types": [TYPE_OTHER],
                          "detail": "其他：列选错（取到上年同期/非本期列）",
                          "cause": "解析取到扣非行的非本期列（上年同期/调整前）",
                          "confidence": "medium", "evidence_text": evidence_text}
            elif abs(act) < abs(tgt) * 1e-4 and abs(act) < 1e6:
                result = {"error_type": TYPE_OTHER, "types": [TYPE_OTHER],
                          "detail": "其他：数值为表格换行/切分后的列片段（非独立扣非单元格）",
                          "cause": "表格换行/切分异常", "confidence": "medium",
                          "evidence_text": evidence_text}
            else:
                result = {"error_type": TYPE_OTHER, "types": [TYPE_OTHER],
                          "detail": "其他：原文扣非值≠东财目标（口径/重述差异，非解析错位）",
                          "cause": "东财目标为最新重述口径，巨潮原报告扣非值不同",
                          "confidence": "high", "evidence_text": evidence_text}
        elif section and "分季度" in section:
            result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                      "detail": "表选错：取到分季度主要财务指标表",
                      "cause": "解析扫描了分季度表（营业收入/单季扣非等）", "confidence": "high",
                      "evidence_text": evidence_text}
        elif section and "非经常性损益" in section:
            result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                      "detail": "表选错：取到非经常性损益明细表",
                      "cause": "解析扫描了非经常性损益明细表", "confidence": "high",
                      "evidence_text": evidence_text}
        elif section == "股东信息" or row in SHAREHOLDER_ROWS:
            result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                      "detail": "表选错：取到股东信息表（股东户数/持股数量）",
                      "cause": "解析扫描了股东信息表", "confidence": "high",
                      "evidence_text": evidence_text}
        elif section and "近两年" in section:
            result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                      "detail": "表选错：取到其他主要指标表（近两年，万元单位）",
                      "cause": "解析扫描了其他主要指标表", "confidence": "high",
                      "evidence_text": evidence_text}
        elif row and row in INCOME_ROWS:
            result = {"error_type": TYPE_ROW, "types": [TYPE_ROW],
                      "detail": f"行标签：取到利润表行（{row}）",
                      "cause": f"解析取到利润表另一行：{row}", "confidence": "high",
                      "evidence_text": evidence_text}
        elif row and row in BALANCE_ROWS:
            result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                      "detail": f"表选错：取到资产负债表行（{row}）",
                      "cause": "解析扫描了资产负债表", "confidence": "high",
                      "evidence_text": evidence_text}
        elif row and row in CASH_ROWS:
            result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                      "detail": f"表选错：取到现金流量表行（{row}）",
                      "cause": "解析扫描了现金流量表", "confidence": "high",
                      "evidence_text": evidence_text}
        elif section:
            result = {"error_type": TYPE_TABLE, "types": [TYPE_TABLE],
                      "detail": f"表选错：取到 {section} 的数值",
                      "cause": "解析扫描了非利润表目标表", "confidence": "medium",
                      "evidence_text": evidence_text}
    if result is None:
        result = _heuristic_error_type(cell, ref)
        result["evidence_text"] = result.get("detail", "")
    if factor and result["error_type"] != TYPE_UNIT and TYPE_UNIT not in result["types"]:
        result["types"].append(TYPE_UNIT)
        result.setdefault("secondary", []).append("单位")
    if unit_issue and result["error_type"] != TYPE_UNIT and TYPE_UNIT not in result["types"]:
        result["types"].append(TYPE_UNIT)
        result.setdefault("secondary", []).append("单位")
    if single_match and result["error_type"] != TYPE_SINGLE and TYPE_SINGLE not in result["types"]:
        result["types"].append(TYPE_SINGLE)
        result.setdefault("secondary", []).append("单季累计")
    anchor = anchor_map.get((cell["symbol"], date))
    result["anchor_status"] = ("已锚定" if anchor and anchor.get("anchored") else "未锚定") if anchor else "-"
    result.pop("secondary", None)
    result["types"] = list(dict.fromkeys(result["types"]))
    result["error_types_secondary"] = [t for t in result["types"] if t != result["error_type"]]
    return result


# ══════════════════════════════ 汇总 / 报告 ══════════════════════════════
def build_summary(cells: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(cells)
    status_counts = {status: 0 for status in (STATUS_OK, STATUS_ERR, STATUS_MISSING, STATUS_NO_TARGET)}
    for cell in cells:
        status_counts[cell["status"]] = status_counts.get(cell["status"], 0) + 1
    errors = [cell for cell in cells if cell["status"] == STATUS_ERR]
    missing = [cell for cell in cells if cell["status"] == STATUS_MISSING]
    type_counts: Dict[str, int] = {error_type: 0 for error_type in ERROR_TYPES}
    type_counts["缺失"] = len(missing)
    secondary_counts: Dict[str, int] = {}
    for cell in errors:
        type_counts[cell["error_type"]] = type_counts.get(cell["error_type"], 0) + 1
        for extra in cell.get("error_types_secondary") or []:
            secondary_counts[extra] = secondary_counts.get(extra, 0) + 1
    tiers: Dict[str, int] = {}
    for cell in errors:
        tier = severity(cell.get("rel_pct"))
        tiers[tier] = tiers.get(tier, 0) + 1
    missing_breakdown: Dict[str, int] = {}
    for cell in missing:
        reason = cell.get("missing_reason") or "未知"
        missing_breakdown[reason] = missing_breakdown.get(reason, 0) + 1
    exact_equal = sum(1 for cell in cells
                      if cell["status"] == STATUS_OK and abs(cell.get("diff") or 0.0) < 0.005)
    within_rounding = sum(1 for cell in cells
                          if cell["status"] == STATUS_OK and 0.005 <= abs(cell.get("diff") or 0.0))
    vintage_errors = [cell for cell in errors
                      if cell["error_type"] == TYPE_OTHER and "重述" in (cell.get("error_cause") or "")]
    parser_errors = [cell for cell in errors if cell not in vintage_errors]
    has_value = total - status_counts[STATUS_MISSING] - status_counts[STATUS_NO_TARGET]
    return {
        "cells_total": total,
        "cells_with_value": has_value,
        "value_rate": round(has_value / total, 4) if total else None,
        "status_counts": status_counts,
        "correct_rate": round(status_counts[STATUS_OK] / total, 4) if total else None,
        "error_rate": round(status_counts[STATUS_ERR] / total, 4) if total else None,
        "error_type_counts": type_counts,
        "error_type_secondary_counts": secondary_counts,
        "severity_tiers": dict(sorted(tiers.items())),
        "missing_breakdown": missing_breakdown,
        "correct_exact_equal_to_target": exact_equal,
        "correct_not_exact_within_tolerance": within_rounding,
        "parser_attributable_error_count": len(parser_errors),
        "target_vintage_error_count": len(vintage_errors),
        "parser_attributable_error_rate": round(len(parser_errors) / total, 4) if total else None,
    }


def build_by_symbol(cells: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    symbols: Dict[str, Dict[str, Any]] = {}
    for cell in cells:
        entry = symbols.setdefault(cell["symbol"], {
            "symbol": cell["symbol"], "code": cell["code"], "name": cell["name"],
            "cells": 0, "correct": 0, "error": 0, "missing": 0,
            "max_abs_rel_pct": None, "max_abs_diff": 0.0, "sum_abs_diff": 0.0,
        })
        entry["cells"] += 1
        if cell["status"] == STATUS_OK:
            entry["correct"] += 1
        elif cell["status"] == STATUS_ERR:
            entry["error"] += 1
            diff = abs(cell.get("diff") or 0.0)
            entry["sum_abs_diff"] += diff
            entry["max_abs_diff"] = max(entry["max_abs_diff"], diff)
            current = entry["max_abs_rel_pct"]
            value = abs(cell.get("rel_pct") or 0.0)
            entry["max_abs_rel_pct"] = value if current is None else max(current, value)
        elif cell["status"] == STATUS_MISSING:
            entry["missing"] += 1
    rows = []
    for entry in symbols.values():
        entry["failed"] = entry["error"] + entry["missing"]
        entry["error_rate"] = round(entry["failed"] / entry["cells"], 4) if entry["cells"] else None
        entry["sum_abs_diff"] = round(entry["sum_abs_diff"], 2)
        entry["max_abs_diff"] = round(entry["max_abs_diff"], 2)
        rows.append(entry)
    rows.sort(key=lambda item: (-item["failed"], -item["error"],
                                -(item["max_abs_rel_pct"] or 0.0)))
    return rows


def build_worst_cells(cells: Sequence[Dict[str, Any]], limit: int = 10) -> List[Dict[str, Any]]:
    errors = [cell for cell in cells if cell["status"] == STATUS_ERR]
    errors.sort(key=lambda item: (-abs(item.get("rel_pct") or 0.0), -abs(item.get("diff") or 0.0)))
    picked = []
    for cell in errors[:limit]:
        picked.append({
            "symbol": cell["symbol"], "name": cell["name"], "date": cell["date"],
            "target": cell["target"], "actual": cell["actual"], "diff": cell["diff"],
            "rel_pct": cell["rel_pct"], "error_type": cell["error_type"],
            "error_detail": cell["error_detail"], "severity": severity(cell.get("rel_pct")),
        })
    return picked


def build_cells(tables: Dict[str, Any], symbols: Sequence[str], targets: Dict[str, Any],
                anchor_map: Dict[Tuple[str, str], Dict[str, Any]],
                ref: Dict[str, Any], evidence: Dict[str, Any]) -> List[Dict[str, Any]]:
    table_rows = {row["symbol"]: row for row in tables.get("rows", [])}
    cells: List[Dict[str, Any]] = []
    for symbol in symbols:
        row = table_rows.get(symbol)
        if row is None:
            raise SystemExit(f"tables.json 缺少 {symbol}")
        code = symbol[-6:]
        for date in PERIODS:
            actual = (row.get("values") or {}).get(date)
            target = ((targets.get("values") or {}).get(date) or {}).get(code)
            rel = relative_pct(actual, target)
            status = cell_status(actual, target)
            missing_reason = None
            if status == STATUS_MISSING:
                missing_reason = (row.get("errors") or {}).get(date) or "未知"
            cell = {
                "symbol": symbol,
                "code": code,
                "name": row.get("name") or symbol,
                "date": date,
                "target": target,
                "actual": actual,
                "diff": None if actual is None or target is None else actual - target,
                "rel_pct": None if rel is None else round(rel, 6),
                "status": status,
                "missing_reason": missing_reason,
                "error_type": None,
                "error_detail": None,
                "error_cause": None,
                "error_types_secondary": [],
                "evidence": None,
                "confidence": None,
                "anchor_status": "-",
            }
            anchor = anchor_map.get((symbol, date))
            if anchor:
                cell["anchor_status"] = "已锚定" if anchor.get("anchored") else "未锚定"
            cells.append(cell)
    # 分类（需要东财参照/PDF 证据）
    for cell in cells:
        if cell["status"] == STATUS_ERR:
            detail = classify_error(cell, ref, (evidence or {}).get("cells") or {}, anchor_map)
            cell["error_type"] = detail["error_type"]
            cell["error_types"] = detail["types"]
            cell["error_types_secondary"] = detail.get("error_types_secondary") or []
            cell["error_detail"] = detail.get("detail")
            cell["error_cause"] = detail.get("cause")
            cell["evidence"] = detail.get("evidence_text")
            cell["confidence"] = detail.get("confidence")
        elif cell["status"] == STATUS_MISSING:
            cell["error_detail"] = f"缺失：{cell['missing_reason']}"
    return cells


def build_anchor_check(anchor: Dict[str, Any], targets: Dict[str, Any]) -> Dict[str, Any]:
    checked = 0
    mismatches = []
    for row in anchor.get("rows", []):
        code = row["symbol"][-6:]
        for item in row.get("dates", []):
            target = ((targets.get("values") or {}).get(item["date"]) or {}).get(code)
            if target is None:
                mismatches.append({"symbol": row["symbol"], "date": item["date"],
                                   "anchor_target": item.get("target"), "cache_target": None})
                continue
            checked += 1
            if not _near(target, item.get("target"), 1e-9):
                mismatches.append({"symbol": row["symbol"], "date": item["date"],
                                   "anchor_target": item.get("target"), "cache_target": target})
    return {"checked": checked, "mismatch_count": len(mismatches), "mismatches": mismatches}


# ══════════════════════════════ 输出 ══════════════════════════════
def write_csv(path: Path, cells: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["代码", "名称", "报告期", "东财目标", "解析值", "绝对差异",
                         "相对差异%", "状态", "错误类型", "细分", "次要问题",
                         "判定依据", "锚定状态"])
        for cell in cells:
            writer.writerow([
                cell["symbol"], cell["name"], cell["date"],
                "" if cell["target"] is None else f"{cell['target']:.2f}",
                "" if cell["actual"] is None else f"{cell['actual']:.2f}",
                "" if cell["diff"] is None else f"{cell['diff']:.2f}",
                "" if cell["rel_pct"] is None else f"{cell['rel_pct']:.4f}",
                cell["status"], cell["error_type"] or "",
                cell["error_detail"] or "",
                "；".join(cell.get("error_types_secondary") or []),
                cell["evidence"] or "",
                cell["anchor_status"],
            ])


def compare_baseline(cells: Sequence[Dict[str, Any]], baseline: Dict[str, Any]) -> Dict[str, Any]:
    base_cells = baseline.get("cells") or {}
    current = {f"{cell['symbol']}|{cell['date']}": cell["status"] for cell in cells}
    regressions, fixes, unchanged, added, changed = [], [], 0, [], []
    for key, status in current.items():
        old = base_cells.get(key)
        if old is None:
            added.append(key)
            continue
        old_status = old.get("status") if isinstance(old, dict) else old
        if old_status == status:
            unchanged += 1
        elif (old_status == STATUS_OK and status != STATUS_OK) or \
                (old_status == STATUS_MISSING and status == STATUS_ERR):
            regressions.append({"cell": key, "from": old_status, "to": status})
        elif (old_status == STATUS_ERR and status == STATUS_OK) or \
                (old_status == STATUS_MISSING and status == STATUS_OK):
            fixes.append({"cell": key, "from": old_status, "to": status})
        else:  # 错误↔缺失：口径变化，单独列出，不计回归
            changed.append({"cell": key, "from": old_status, "to": status})
    removed = [key for key in base_cells if key not in current]
    return {"baseline_generated_at": baseline.get("generated_at"),
            "unchanged": unchanged, "fixes": fixes, "regressions": regressions,
            "changed_between_error_and_missing": changed,
            "added_cells": added, "removed_cells": removed,
            "regression_count": len(regressions), "fix_count": len(fixes)}


def _symbols_from_anchor(anchor: Dict[str, Any]) -> List[str]:
    return sorted({row["symbol"] for row in anchor.get("rows", [])})


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cninfo_qa", description=__doc__.splitlines()[0])
    parser.add_argument("--tables", default="reports/cninfo_tables/tables.json")
    parser.add_argument("--anchor", default="reports/cninfo_period_anchor/anchor.json")
    parser.add_argument("--out-dir", default="reports/cninfo_qa")
    parser.add_argument("--target-cache", default="reports/cninfo_qa/east_targets.json")
    parser.add_argument("--ref-cache", default="reports/cninfo_qa/east_ref.json")
    parser.add_argument("--pdf-evidence", default="reports/cninfo_qa/pdf_evidence.json")
    parser.add_argument("--pdf-cache", default="", help="本地巨潮 PDF 缓存目录（只读；可留空）")
    parser.add_argument("--refresh-targets", action="store_true", help="重新取东财目标快照")
    parser.add_argument("--refresh-ref", action="store_true", help="重新取东财参照表快照")
    parser.add_argument("--baseline", default="", help="baseline.json；给出时输出回归对比")
    parser.add_argument("--write-baseline", action="store_true", help="把本次结果写成 baseline.json")
    parser.add_argument("--fail-on-regression", action="store_true", help="有回归时退出码 1")
    args = parser.parse_args(argv)

    started = time.time()
    tables_path = (ROOT / args.tables).resolve()
    anchor_path = (ROOT / args.anchor).resolve()
    out_dir = (ROOT / args.out_dir).resolve()
    tables = read_json(tables_path)
    anchor = read_json(anchor_path)
    symbols = _symbols_from_anchor(anchor)
    print(f"tables: {tables_path}")
    print(f"anchor: {anchor_path} · {len(symbols)} 只")
    if len(symbols) != 21:
        raise SystemExit(f"anchor.json 预期 21 只，实际 {len(symbols)}")
    if len(tables.get("rows", [])) != len(symbols):
        raise SystemExit(f"tables.json 行数 {len(tables.get('rows', []))} 与 anchor {len(symbols)} 不一致")

    target_cache_path = (ROOT / args.target_cache).resolve()
    ref_cache_path = (ROOT / args.ref_cache).resolve()
    evidence_path = (ROOT / args.pdf_evidence).resolve()

    if target_cache_path.exists() and not args.refresh_targets:
        targets = read_json(target_cache_path)
        print(f"东财目标快照: {target_cache_path}（{targets.get('generated_at')}）")
    else:
        print("取东财目标快照 ...", flush=True)
        targets = fetch_targets(symbols, PERIODS)
        write_json(target_cache_path, targets)
        print(f"东财目标快照已保存: {target_cache_path}")

    if ref_cache_path.exists() and not args.refresh_ref:
        ref = read_json(ref_cache_path)
        print(f"东财参照快照: {ref_cache_path}（{ref.get('generated_at')}）")
    else:
        print("取东财参照表快照 ...", flush=True)
        ref = fetch_refs(symbols)
        write_json(ref_cache_path, ref)
        print(f"东财参照快照已保存: {ref_cache_path}")

    if evidence_path.exists():
        evidence = read_json(evidence_path)
        print(f"PDF 证据快照: {evidence_path}（{evidence.get('generated_at')}）")
    elif args.pdf_cache and Path(args.pdf_cache).is_dir():
        print(f"提取 PDF 证据: {args.pdf_cache}", flush=True)
        probe_cells = []
        for symbol in symbols:
            row = {item["symbol"]: item for item in tables.get("rows", [])}[symbol]
            for date in PERIODS:
                actual = (row.get("values") or {}).get(date)
                target = (((targets.get("values") or {}).get(date) or {}).get(symbol[-6:]))
                status = cell_status(actual, target)
                if status == STATUS_ERR:
                    probe_cells.append({"symbol": symbol, "code": symbol[-6:], "date": date,
                                        "actual": actual, "target": target, "status": status})
        evidence = build_pdf_evidence(probe_cells, Path(args.pdf_cache))
        write_json(evidence_path, evidence)
        print(f"PDF 证据快照已保存: {evidence_path}")
    else:
        evidence = {"cells": {}}
        print("无 PDF 证据快照（--pdf-cache 未提供），使用东财参照启发式分类")

    anchor_map = {(row["symbol"], item["date"]): item
                  for row in anchor.get("rows", []) for item in row.get("dates", [])}
    cells = build_cells(tables, symbols, targets, anchor_map, ref, evidence)
    summary = build_summary(cells)
    by_symbol = build_by_symbol(cells)
    worst_cells = build_worst_cells(cells, 10)
    anchor_check = build_anchor_check(anchor, targets)

    type_counts = summary["error_type_counts"]
    parser_other = type_counts[TYPE_OTHER] - summary["target_vintage_error_count"]
    tables_meta = file_meta(tables_path)
    findings = [
        f"验收对象：reports/cninfo_tables/tables.json（sha256 {tables_meta['sha256'][:16]}…，mtime {tables_meta['mtime']}）"
        f"，21 只 × 9 期 = {summary['cells_total']} 格；目标源：东财 DMSK RPT_DMSK_FN_INCOME."
        f"DEDUCT_PARENT_NETPROFIT（screener.fetch_date('income', 报告期) 快照）。",
        f"总计：正确 {summary['status_counts'][STATUS_OK]} · 错误 {summary['status_counts'][STATUS_ERR]} "
        f"· 缺失 {summary['status_counts'][STATUS_MISSING]}（有值率 {summary['value_rate']*100:.1f}%，"
        f"正确率 {summary['correct_rate']*100:.1f}%）。缺失不计入错误："
        + "、".join(f"{key} {value}" for key, value in summary["missing_breakdown"].items()) + "。",
        f"错误构成：解析取错单元格/单位 {summary['parser_attributable_error_count']} 格"
        f"（总资产 {type_counts[TYPE_ASSETS]}、单季累计 {type_counts[TYPE_SINGLE]}、单位 {type_counts[TYPE_UNIT]}、"
        f"行标签 {type_counts[TYPE_ROW]}、表选错 {type_counts[TYPE_TABLE]}、其他中解析类 {parser_other}）；"
        f"东财目标口径/重述差异 {summary['target_vintage_error_count']} 格（巨潮原报告扣非行读数正确，"
        f"但东财目标为最新重述口径）。",
        f"正确率含目标锚定成分：{summary['correct_exact_equal_to_target']} 个正确格与东财目标分厘不差。"
        "解析器 cninfo_table_parser.parse_pdf 在候选集上取距目标最近者，且目标数字字符串出现在原文时"
        "直接把目标加入候选（scripts/cninfo_table_parser.py:199-207）；因此正确率不能当作盲解析精度，"
        "建议后续加“无目标锚定”模式复测盲精度。",
        f"anchor.json 的 {anchor_check['checked']} 个锚点目标与本次东财快照逐格一致"
        f"（不一致 {anchor_check['mismatch_count']} 处），说明差异来自解析/口径而非目标漂移。",
        "错误分类证据来自东财三表参照快照与本地巨潮 PDF 缓存（只读、未重新下载）；"
        f"{summary['target_vintage_error_count']} 格“口径/重述”为推定（巨潮原报告值与东财最新值不同），"
        "无逐行 PDF 复核不能断言重述来源。",
    ]
    if tables_meta["mtime"] < file_meta(ROOT / "scripts/cninfo_table_parser.py")["mtime"]:
        findings.append(
            "注意：当前 scripts/cninfo_table_parser.py 的 mtime 晚于本 tables.json 快照（解析器在本快照生成后有改动）。"
            "本验收固定的是快照结果；重新生成 tables.json 后请重跑本脚本，并用 baseline.json 对比回归。")

    payload: Dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "task": "21 只差异股巨潮扣非解析回归验收（21 × 9 = 189 格）",
        "tolerance": "相对差 = (解析值-东财目标)/|东财目标|；|相对差| ≤ 0.1% 判正确，>0.1% 判错误；无解析值判缺失（不计入错误）",
        "target_source": targets.get("source"),
        "target_field": targets.get("field"),
        "periods": list(PERIODS),
        "symbols": symbols,
        "inputs": {
            "tables": file_meta(tables_path),
            "anchor": file_meta(anchor_path),
            "east_targets": file_meta(target_cache_path) if target_cache_path.exists() else None,
            "east_ref": file_meta(ref_cache_path) if ref_cache_path.exists() else None,
            "pdf_evidence": file_meta(evidence_path) if evidence_path.exists() else None,
        },
        "checks": {
            "grid_expected": len(symbols) * len(PERIODS),
            "grid_actual": len(cells),
            "targets_present": sum(1 for cell in cells if cell["target"] is not None),
            "anchor_target_consistency": anchor_check,
            "all_symbols_present": True,
        },
        "summary": summary,
        "error_type_distribution": {key: value for key, value in summary["error_type_counts"].items()
                                    if key != "缺失"},
        "error_type_secondary_distribution": summary["error_type_secondary_counts"],
        "missing_breakdown": summary["missing_breakdown"],
        "findings": findings,
        "by_symbol": by_symbol,
        "worst_stocks": by_symbol[:5],
        "worst_cells": worst_cells,
        "cells": cells,
    }
    if anchor_check["mismatch_count"]:
        payload["checks"]["warning"] = "anchor.json 目标与东财快照不一致，见 anchor_target_consistency.mismatches"

    if args.baseline:
        baseline_path = (ROOT / args.baseline).resolve()
        baseline = read_json(baseline_path)
        payload["baseline_comparison"] = compare_baseline(cells, baseline)
    if args.write_baseline:
        baseline_out = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "tables_sha256": payload["inputs"]["tables"]["sha256"],
            "summary": summary,
            "cells": {f"{cell['symbol']}|{cell['date']}": {"status": cell["status"],
                                                            "actual": cell["actual"],
                                                            "target": cell["target"]}
                      for cell in cells},
        }
        write_json(out_dir / "baseline.json", baseline_out)
        print(f"baseline 已写入: {out_dir / 'baseline.json'}")

    write_json(out_dir / "qa.json", payload)
    write_csv(out_dir / "qa.csv", cells)

    print("")
    print("=" * 78)
    print(f"189 格：正确 {summary['status_counts'][STATUS_OK]} · 错误 {summary['status_counts'][STATUS_ERR]} "
          f"· 缺失 {summary['status_counts'][STATUS_MISSING]}（有值率 {summary['value_rate']*100:.1f}%）")
    print("错误类型：" + " · ".join(f"{key} {value}" for key, value in summary["error_type_counts"].items()))
    print("严重度：" + " · ".join(f"{key} {value}" for key, value in summary["severity_tiers"].items()))
    print("失败最多：" + " · ".join(f"{row['symbol']} {row['failed']}/9" for row in by_symbol[:5]))
    print("最严重 10 格：")
    for index, cell in enumerate(worst_cells, 1):
        print(f"  {index:2d}. {cell['symbol']} {cell['date']} {cell['error_type']} "
              f"rel={cell['rel_pct']:+.4f}% target={cell['target']:,.2f} actual={cell['actual']:,.2f}")
    if payload.get("baseline_comparison"):
        comparison = payload["baseline_comparison"]
        print(f"baseline：回归 {comparison['regression_count']} · 修复 {comparison['fix_count']} "
              f"· 不变 {comparison['unchanged']}")
    print(f"输出: {out_dir / 'qa.json'} · {out_dir / 'qa.csv'}")
    print(f"耗时 {time.time() - started:.1f}s")

    if args.fail_on_regression and payload.get("baseline_comparison", {}).get("regression_count"):
        print("存在回归，退出码 1")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
