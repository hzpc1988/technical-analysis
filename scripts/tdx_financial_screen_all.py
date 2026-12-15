#!/usr/bin/env python3
"""财务先行 · 全 A 向量化筛选（通达信专业财务数据）。

顺序：财务条件 → 技术条件。
- 财务条件 CWTJ = 条件1（TTM 环比）AND 条件2（单季同比）；
- 一次性对全市场做向量化筛选，输出候选代码，再交给技术扫描；
- 只对候选做技术计算，避免先扫 5000+ 只。

用法::

    python scripts/tdx_financial_screen_all.py --out-dir reports/fin_screen_all
    # 生成 reports/fin_screen_all/candidates.txt
    python scripts/tdx_local_scan.py --symbols-file reports/fin_screen_all/candidates.txt \
        --out-dir reports/tdx_financial_first
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence

if __name__ == "__main__":
    _repo_root = Path(__file__).resolve().parents[1]
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(_repo_root)

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
from scripts._atomic import write_json_atomic, write_text_atomic  # noqa: E402
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.tdx_financial_condition import PERIODS, load_periods  # noqa: E402


def _symbol(code: str) -> str:
    code = str(code).zfill(6)
    if code.startswith("6"):
        return "sh" + code
    if code.startswith(("0", "3")):
        return "sz" + code
    return "bj" + code


def screen(periods, *, latest_only: bool = False):
    periods = {p: df[~df.index.duplicated(keep="first")] for p, df in periods.items()}
    codes = sorted({str(c).zfill(6) for df in periods.values() for c in df.index})
    ttm = np.vstack([periods[p]["col309"].reindex(codes).to_numpy(dtype=float) for p in PERIODS])
    single = np.vstack([periods[p]["col233"].reindex(codes).to_numpy(dtype=float) for p in PERIODS])

    # 条件1：TTM 三季 >10000 万、环比、近 4 季最高
    v0, v1, v2, v3 = ttm[0], ttm[1], ttm[2], ttm[3]
    prior4 = ttm[4:8]
    with np.errstate(invalid="ignore", divide="ignore"):
        g1 = (v0 - v1) / np.abs(v1) * 100.0
        g2 = (v1 - v2) / np.abs(v2) * 100.0
        g3 = (v2 - v3) / np.abs(v3) * 100.0
    # 公式只要求本季/上1季/上2季 >10000；上3季是分母，只要求可定义（非0）
    valid_abs = (v0 > 10000) & (v1 > 10000) & (v2 > 10000) & np.isfinite(v3) & (v3 != 0)
    valid_prior = np.all(np.isfinite(prior4), axis=0)
    prior_safe = np.where(np.isfinite(prior4), prior4, -np.inf)
    prior_max = np.max(prior_safe, axis=0)
    cwtj1 = (valid_abs & valid_prior & (v0 > prior_max)
             & (g1 >= 5) & (g2 >= 3) & (g3 >= 3) & ((g1 + g2 + g3) >= 15))

    # 条件2：最近三季单季扣非同比；负基数分母取绝对值
    q0, q1, q2 = single[0], single[1], single[2]
    old0, old1, old2 = single[4], single[5], single[6]
    with np.errstate(invalid="ignore", divide="ignore"):
        g4_1 = (q0 - old0) / np.abs(old0) * 100.0
        g4_2 = (q1 - old1) / np.abs(old1) * 100.0
        g4_3 = (q2 - old2) / np.abs(old2) * 100.0
    valid_base = (np.isfinite(q0) & np.isfinite(q1) & np.isfinite(q2)
                  & np.isfinite(old0) & np.isfinite(old1) & np.isfinite(old2)
                  & (old0 != 0) & (old1 != 0) & (old2 != 0))
    cwtj3 = valid_base & (g4_1 >= 10) & (g4_2 >= 10) & (g4_3 >= 10)
    cwtj = cwtj1 & cwtj3

    rows = []
    for i, code in enumerate(codes):
        if not bool(cwtj[i]):
            continue
        rows.append({
            "code": code,
            "symbol": _symbol(code),
            "CWTJ": True,
            "g1": float(g1[i]), "g2": float(g2[i]), "g3": float(g3[i]),
            "g4": [float(g4_1[i]), float(g4_2[i]), float(g4_3[i])],
            "ttm": [None if not np.isfinite(x) else float(x) for x in ttm[:, i]],
            "single": [None if not np.isfinite(x) else float(x) for x in single[:, i]],
        })
    return {"total": len(codes), "candidates": rows}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="tdx_financial_screen_all")
    parser.add_argument("--cache", default="reports/tdx_financial_cache")
    parser.add_argument("--east-cache", default="reports/tdx_financial_cache_east")
    parser.add_argument("--source", choices=("auto", "tdx", "eastmoney"), default="auto")
    parser.add_argument("--out-dir", default="reports/fin_screen_all")
    args = parser.parse_args(argv)
    started = time.time()
    source = "tdx-professional-financial"
    if args.source == "eastmoney":
        from scripts.eastmoney_financial_periods import load_periods as load_periods_east
        periods = load_periods_east(Path(args.east_cache))
        source = "eastmoney-dmsk"
    else:
        try:
            periods = load_periods(Path(args.cache))
        except Exception as exc:
            if args.source == "tdx":
                raise
            print(f"[回退] 通达信财务包不可用：{type(exc).__name__}: {exc}", flush=True)
            from scripts.eastmoney_financial_periods import load_periods as load_periods_east
            periods = load_periods_east(Path(args.east_cache))
            source = "eastmoney-dmsk"
    result = screen(periods)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result["source"] = source
    write_json_atomic(out / "financial_candidates.json", result)
    symbols = [row["symbol"] for row in result["candidates"]]
    write_text_atomic(out / "candidates.txt", "\n".join(symbols) + "\n")
    print(f"全市场 {result['total']} · 财务候选 {len(symbols)} · {time.time()-started:.1f}s → {out}")
    return 0


if __name__ == "__main__":
    _code = main()
    if _code == 0:
        try:
            from scripts.cleanup import post_task_cleanup
            post_task_cleanup()
        except Exception as _exc:  # noqa: BLE001
            print(f"[清理警告] {type(_exc).__name__}: {_exc}", file=sys.stderr)
    raise SystemExit(_code)
