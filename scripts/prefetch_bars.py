#!/usr/bin/env python3
"""批量预取日线到本地目录，供条件扫描高速读取。

目标：一次下载，多次扫描。扫描器加 ``--local-data <目录>`` 后不再逐只请求网络，
完整 A 股的重复扫描可以做到分钟级（取决于本机多核/磁盘）。

用法::

    python scripts/prefetch_bars.py --all-a --source eastmoney --out-dir reports/tas_local_bars
    python scripts/prefetch_bars.py --universe reports/all_a_universe.txt --limit 100
    python scripts/prefetch_bars.py --all-a --refresh        # 覆盖已有文件

文件：``cn_sh600519.csv``（date/open/high/low/close/volume），可被
``LocalBarProvider`` / ``scan_condition.py --local-data`` 直接读取。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.cli import _fetch_with_history  # noqa: E402
from tas.data.eastmoney import fetch_cn_a_share_list  # noqa: E402
from tas.data.feed import DataFeed  # noqa: E402
from tas.skill.resolve import resolve_instrument  # noqa: E402
from scripts.scan_condition import load_universe  # noqa: E402
from tas.engine.condition import MIN_BARS_FOR_ALL_GROUPS  # noqa: E402

MIN_BARS = MIN_BARS_FOR_ALL_GROUPS


def _path_for(out_dir: Path, symbol: str) -> Path:
    safe = symbol.replace(":", "_").replace("^", "idx_").replace(".", "_")
    return out_dir / f"cn_{safe}.csv"


def _fetch_one(feed: DataFeed, symbol: str, out_dir: Path, start: str, refresh: bool) -> Dict[str, Any]:
    instrument = resolve_instrument(symbol, use_network=False)
    target = _path_for(out_dir, instrument.symbol)
    if target.exists() and not refresh:
        return {"symbol": instrument.symbol, "status": "skip", "path": str(target)}
    bars = _fetch_with_history(feed, instrument, start, None, None, min_bars=MIN_BARS)
    frame = bars.frame.copy()
    frame.index.name = "date"
    frame.to_csv(target, encoding="utf-8-sig")
    return {
        "symbol": instrument.symbol, "status": "ok", "path": str(target),
        "rows": len(frame), "first": bars.first_date, "last": bars.last_date,
        "source": bars.source,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="prefetch_bars", description="批量预取 A 股日线到本地目录")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--all-a", action="store_true", help="全 A（东财列表，缓存到 reports/all_a_universe.txt）")
    source.add_argument("--universe", help="股票池文件 TXT/CSV/JSON")
    source.add_argument("--symbols", nargs="+", help="直接代码列表")
    parser.add_argument("--limit", type=int, default=0, help="最多多少只（0=全部）")
    parser.add_argument("--out-dir", default="reports/tas_local_bars", help="本地行情目录")
    parser.add_argument("--refresh-universe", action="store_true", help="强制刷新全A列表缓存")
    parser.add_argument("--all-a-cache", default="reports/all_a_universe.txt")
    parser.add_argument("--start", default="2018-01-01", help="起始日（要覆盖 1024N 根）")
    parser.add_argument("--source", choices=["eastmoney", "tencent"], default="eastmoney")
    parser.add_argument("--workers", type=int, default=4, help="并发取数线程数")
    parser.add_argument("--refresh", action="store_true", help="覆盖已有本地文件")
    parser.add_argument("--offline", action="store_true", help="只读本地，不联网")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.symbols:
        symbols = list(dict.fromkeys(str(s).strip() for s in args.symbols if str(s).strip()))
    elif args.all_a:
        cache = Path(args.all_a_cache)
        if cache.exists() and not args.refresh_universe:
            symbols = load_universe(str(cache))
            print(f"[全A] 使用缓存：{cache}（{len(symbols)} 只）", flush=True)
        else:
            print("[全A] 拉取东方财富全 A 列表……", flush=True)
            symbols = [item.symbol for item in fetch_cn_a_share_list()]
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text("\n".join(symbols) + "\n", encoding="utf-8")
    else:
        symbols = load_universe(args.universe)
    if args.limit and args.limit > 0:
        symbols = symbols[: args.limit]
    if not symbols:
        print("[错误] 股票池为空", file=sys.stderr)
        return 2

    feed = DataFeed(offline=bool(args.offline), eastmoney=bool(args.source == "eastmoney"))
    started = time.time()
    rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    workers = max(1, int(args.workers or 1))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(_fetch_one, feed, symbol, out_dir, args.start, args.refresh): symbol
            for symbol in symbols
        }
        for index, future in enumerate(as_completed(futures), 1):
            try:
                row = future.result()
                rows.append(row)
                print(f"[{index}/{len(symbols)}] {row['symbol']} {row['status']} {row.get('rows', '')}", flush=True)
            except Exception as exc:  # noqa: BLE001 - 单只失败不中断
                symbol = futures[future]
                errors.append({"symbol": symbol, "error": f"{type(exc).__name__}: {exc}"})
                print(f"[{index}/{len(symbols)}] {symbol} 错误：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)

    manifest = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "out_dir": str(out_dir),
        "requested": len(symbols),
        "ok": sum(1 for row in rows if row["status"] == "ok"),
        "skipped": sum(1 for row in rows if row["status"] == "skip"),
        "errors": errors,
        "elapsed_s": round(time.time() - started, 1),
        "rows": rows,
    }
    (out_dir / "prefetch_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n预取完成：{len(symbols)} 只 · 成功 {manifest['ok']} · 跳过 {manifest['skipped']} · 失败 {len(errors)} · {manifest['elapsed_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
