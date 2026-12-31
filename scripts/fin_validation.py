"""TDX 财务候选与东财 DMSK 的全期双查（15 个可比点）。

TTM 扣非：8 个报告期，候选单位为万元、东财原始单位为元；
单季扣非：7 个报告期，候选与东财均为元。
只有可比点齐全、且每点相对差都在容差内，才允许标记“一致”。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional


DEFAULT_TOLERANCE = 0.001
TTM_DATES = (
    "2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31",
    "2025-09-30", "2025-06-30", "2025-03-31", "2024-12-31",
)
SINGLE_DATES = (
    "2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31",
    "2025-09-30", "2025-06-30", "2025-03-31",
)


def load_dmsk_cache(path: Path | str) -> Dict[str, Any]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("东财 DMSK 缓存格式不是对象")
    return payload


def _prev_quarter(date: str) -> Optional[str]:
    year, month = int(date[:4]), int(date[5:7])
    if month == 3:
        return None
    month_day = {6: ("03", "31"), 9: ("06", "30"), 12: ("09", "30")}[month]
    return f"{year}-{month_day[0]}-{month_day[1]}"


def _number(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _cumulative(east: Mapping[str, Any], code: str) -> Dict[str, float]:
    values: Dict[str, float] = {}
    for date, rows in east.items():
        if not isinstance(rows, dict):
            continue
        item = rows.get(code)
        if not isinstance(item, dict):
            continue
        value = _number(item.get("deduct"))
        if value is not None:
            values[str(date)] = value
    return values


def _east_single(cumulative: Mapping[str, float], date: str) -> Optional[float]:
    current = cumulative.get(date)
    if current is None:
        return None
    previous_date = _prev_quarter(date)
    if previous_date is None:
        return current
    previous = cumulative.get(previous_date)
    if previous is None:
        return None
    return current - previous


def _east_ttm(cumulative: Mapping[str, float], date: str) -> Optional[float]:
    current = cumulative.get(date)
    if current is None:
        return None
    if date.endswith("12-31"):
        return current
    year = int(date[:4])
    annual = cumulative.get(f"{year - 1}-12-31")
    same_period = cumulative.get(f"{year - 1}-{date[5:]}")
    if annual is None or same_period is None:
        return None
    return current + annual - same_period


def _relative_difference(left: Optional[float], right: Optional[float]) -> Optional[float]:
    if left is None or right is None:
        return None
    denominator = max(abs(left), abs(right))
    if denominator == 0:
        return 0.0
    return abs(left - right) / denominator


def compare_candidate(
    candidate: Mapping[str, Any],
    east: Mapping[str, Any],
    tolerance: float = DEFAULT_TOLERANCE,
) -> Dict[str, Any]:
    """比较一只候选的全部 15 个点；缺值单列，不把缺值算作一致。"""
    code = str(candidate.get("code") or str(candidate.get("symbol") or "")[-6:]).zfill(6)
    cumulative = _cumulative(east, code)
    ttm_values = list(candidate.get("ttm") or [])
    single_values = list(candidate.get("single") or [])
    ttm_diffs: List[Dict[str, Any]] = []
    single_diffs: List[Dict[str, Any]] = []
    ttm_missing: List[str] = []
    single_missing: List[str] = []
    compared_ttm = 0
    compared_single = 0

    for offset, date in enumerate(TTM_DATES):
        raw = ttm_values[offset] if offset < len(ttm_values) else None
        tdx = _number(raw)
        tdx = None if tdx is None else tdx * 1e4
        east_value = _east_ttm(cumulative, date)
        if tdx is None or east_value is None:
            ttm_missing.append(date)
            continue
        relative = _relative_difference(tdx, east_value) or 0.0
        compared_ttm += 1
        if relative > tolerance:
            ttm_diffs.append({
                "date": date, "tdx": tdx, "east": east_value,
                "rel_pct": round(relative * 100, 4),
            })

    for offset, date in enumerate(SINGLE_DATES):
        raw = single_values[offset] if offset < len(single_values) else None
        tdx = _number(raw)
        east_value = _east_single(cumulative, date)
        if tdx is None or east_value is None:
            single_missing.append(date)
            continue
        relative = _relative_difference(tdx, east_value) or 0.0
        compared_single += 1
        if relative > tolerance:
            single_diffs.append({
                "date": date, "tdx": tdx, "east": east_value,
                "rel_pct": round(relative * 100, 4),
            })

    complete = not ttm_missing and not single_missing
    consistent = complete and not ttm_diffs and not single_diffs
    if ttm_diffs or single_diffs:
        status = "有差异"
    elif not complete:
        status = "覆盖不完整"
    else:
        status = "一致"
    return {
        "ttm_diffs": ttm_diffs,
        "single_diffs": single_diffs,
        "ttm_missing": ttm_missing,
        "single_missing": single_missing,
        "compared_ttm": compared_ttm,
        "compared_single": compared_single,
        "consistent": consistent,
        "status": status,
    }
