#!/usr/bin/env python3
"""性能 / 规模基准（第 4 项）：单标的耗时、全市场投影、并行预算。

用法::

    python scripts/bench_divergence.py --sizes 800,2000,5000,10000 --repeats 3
    python scripts/bench_divergence.py --json

输出：``reports/validation/bench_divergence.json`` + ``.md``。
只测计算（合成数据），不联网；用于判断全市场扫描是否可行、并防止 O(n²) 退化。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.engine import divergence  # noqa: E402


def synthetic_close(n: int, seed: int = 20261113) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return 100.0 + np.cumsum(rng.normal(0.0, 1.0, int(n)))


def benchmark(sizes: Sequence[int], *, repeats: int = 1, symbols: int = 5000, workers: int = 4) -> Dict[str, Any]:
    repeats = max(1, int(repeats))
    rows: List[Dict[str, Any]] = []
    for size in sizes:
        close = synthetic_close(int(size))
        times: List[float] = []
        for _ in range(repeats):
            started = time.perf_counter()
            divergence.analyze(dataframe_from_close(close))
            times.append(time.perf_counter() - started)
        seconds = min(times) if repeats > 1 else times[0]
        rows.append(
            {
                "bars": int(size),
                "seconds": round(seconds, 6),
                "ms_per_1000_bars": round(seconds / max(1, size) * 1000 * 1000, 3),
                "projected_full_market_minutes_1_worker": round(seconds * symbols / 60.0, 2),
                "projected_full_market_minutes_workers": round(seconds * symbols / max(1, workers) / 60.0, 2),
            }
        )
    return {
        "schema": 1,
        "sizes": [int(x) for x in sizes],
        "repeats": repeats,
        "projection": {"symbols": int(symbols), "workers": int(workers)},
        "rows": rows,
        "note": "合成数据、只测计算；真实全市场还受取数/IO 限制，批量分析需自行处理缓存与并发。",
    }


def dataframe_from_close(close: np.ndarray):
    import pandas as pd

    return pd.DataFrame({"close": close}, index=pd.bdate_range("2020-01-01", periods=len(close)))


def write_outputs(summary: Dict[str, Any], out_dir: str = "reports/validation") -> Dict[str, str]:
    out = ROOT / out_dir
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "bench_divergence.json"
    md_path = out / "bench_divergence.md"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# 背离计算性能基准",
        "",
        f"- 规模：{', '.join(str(x) for x in summary['sizes'])} 根",
        f"- 投影：{summary['projection']['symbols']} 标的 / {summary['projection']['workers']} 并发",
        f"- {summary['note']}",
        "",
        "| 根数 | 秒 | ms/千根 | 全市场(1 worker, 分钟) | 全市场(并发, 分钟) |",
        "|---:|---:|---:|---:|---:|",
    ]
    for row in summary["rows"]:
        lines.append(
            f"| {row['bars']} | {row['seconds']} | {row['ms_per_1000_bars']} | "
            f"{row['projected_full_market_minutes_1_worker']} | {row['projected_full_market_minutes_workers']} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path.relative_to(ROOT)), "md": str(md_path.relative_to(ROOT))}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bench_divergence", description="背离计算性能基准")
    parser.add_argument("--sizes", default="800,2000,5000,10000", help="根数列表，逗号分隔")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--symbols", type=int, default=5000, help="全市场投影标的数")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out-dir", default="reports/validation")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    sizes = tuple(int(x) for x in str(args.sizes).split(",") if x.strip())
    summary = benchmark(sizes, repeats=args.repeats, symbols=args.symbols, workers=args.workers)
    summary["outputs"] = write_outputs(summary, out_dir=args.out_dir)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for row in summary["rows"]:
            print(
                f"{row['bars']:>6} 根：{row['seconds']:.4f}s，"
                f"全市场 {row['projected_full_market_minutes_workers']} 分钟（{summary['projection']['workers']} 并发）"
            )
        print(f"[完成] 输出：{summary['outputs']['json']} / {summary['outputs']['md']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
