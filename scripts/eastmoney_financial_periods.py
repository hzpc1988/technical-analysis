#!/usr/bin/env python3
"""东财 DMSK 财务数据 → 与通达信 gpcw 同结构的 col233/col309。

DMSK 给的是累计扣非；本模块转成单季和 TTM，单位万元。
仅作为通达信财务包不可用时的回退；结果标 source=eastmoney_dmsk。
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cninfo_parser_v2 import fetch_east_targets  # noqa: E402
from scripts.tdx_financial_condition import PERIODS  # noqa: E402


def _period(compact: str) -> str:
    return f"{compact[:4]}-{compact[4:6]}-{compact[6:8]}"


def _prev_quarter(compact: str) -> Optional[str]:
    year, month, _ = int(compact[:4]), int(compact[4:6]), compact[6:8]
    if month == 3:
        return None
    prev = {6: "0331", 9: "0630", 12: "0930"}.get(month)
    return f"{year}{prev}" if prev else None


def load_periods(cache_dir: Path | str = "reports/tdx_financial_cache_east") -> Dict[str, pd.DataFrame]:
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    extra = ("20240630", "20240331", "20231231")  # 用于算最老单季，以及最老 TTM
    all_periods = list(PERIODS) + list(extra)
    periods = [_period(p) for p in all_periods]
    raw = fetch_east_targets(periods, cache_path=cache_dir / "dmsk_periods.json")
    # raw: {period: {code: {deduct, name}}}, deduct 单位元
    cumulative: Dict[str, Dict[str, float]] = {}
    for p in periods:
        values = {}
        for code, item in (raw.get(p) or {}).items():
            try:
                values[str(code).zfill(6)] = float(item["deduct"]) / 10000.0
            except (TypeError, ValueError, KeyError):
                continue
        cumulative[p] = values

    # 单季 = 本季累计 - 上季累计；Q1 直接用累计；缺上季则缺失。
    single: Dict[str, Dict[str, float]] = {}
    for compact in all_periods:
        p = _period(compact)
        prev = _prev_quarter(compact)
        cur = cumulative.get(p) or {}
        prev_values = cumulative.get(_period(prev)) if prev else {}
        if prev and not prev_values:
            single[p] = {}
            continue
        single[p] = {
            code: (value - prev_values[code] if prev and code in prev_values else value)
            for code, value in cur.items()
        }

    order = list(all_periods)  # 从新到旧
    out: Dict[str, pd.DataFrame] = {}
    for index, compact in enumerate(order):
        if compact not in PERIODS:
            continue
        p = _period(compact)
        codes = sorted((cumulative.get(p) or {}).keys())
        col233: List[Optional[float]] = []
        col309: List[Optional[float]] = []
        for code in codes:
            q = single.get(p, {}).get(code)
            parts = [single.get(_period(order[index + k]), {}).get(code) if index + k < len(order) else None for k in range(4)]
            ttm = sum(parts) if all(x is not None and math.isfinite(x) for x in parts) else None
            col233.append(q if q is not None and math.isfinite(q) else float("nan"))
            col309.append(ttm if ttm is not None else float("nan"))
        df = pd.DataFrame({"col233": col233, "col309": col309}, index=codes)
        df.attrs["names"] = {str(code): str((raw.get(p) or {}).get(code, {}).get("name") or code) for code in codes}
        out[compact] = df
    return out


def main() -> int:
    data = load_periods()
    print(json.dumps({k: len(v) for k, v in data.items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
