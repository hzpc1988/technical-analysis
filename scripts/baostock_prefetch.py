#!/usr/bin/env python3
"""Baostock 批量预取：把指定股票池日线落到本地 CSV，供 scan_condition --local-data。

Baostock 是单连接、逐只接口；本脚本只负责一个分片，方便外部启动多个进程并行。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.data.baostock_provider import baostock_code  # noqa: E402
from scripts.scan_condition import load_universe  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="baostock_prefetch", description="Baostock 分片预取日线")
    parser.add_argument("--universe", required=True, help="股票池文件（每行一个代码）")
    parser.add_argument("--out-dir", required=True, help="本地 CSV 输出目录")
    parser.add_argument("--start", default="2018-01-01")
    parser.add_argument("--end", default="2026-11-27")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--refresh", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    symbols = load_universe(args.universe)
    if args.offset:
        symbols = symbols[args.offset:]
    if args.limit:
        symbols = symbols[: args.limit]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    import baostock as bs
    login = bs.login()
    if login.error_code != "0":
        print(f"[错误] Baostock 登录失败：{login.error_msg}", file=sys.stderr)
        return 1
    started = time.time()
    ok = skipped = failed = 0
    try:
        for index, symbol in enumerate(symbols, 1):
            target = out_dir / f"cn_{symbol.replace(':', '_')}.csv"
            if target.exists() and not args.refresh:
                skipped += 1
                continue
            code = baostock_code(symbol)
            try:
                rs = bs.query_history_k_data_plus(
                    code, "date,open,high,low,close,volume",
                    start_date=args.start, end_date=args.end, frequency="d", adjustflag="2",
                )
                rows: List[List[str]] = []
                while rs.error_code == "0" and rs.next():
                    rows.append(rs.get_row_data())
                if not rows:
                    raise RuntimeError("空数据")
                frame = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
                frame.to_csv(target, encoding="utf-8-sig", index=False)
                ok += 1
                if index % 20 == 0:
                    print(f"[{index}/{len(symbols)}] ok={ok} skip={skipped} fail={failed} {time.time()-started:.0f}s", flush=True)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"[{index}/{len(symbols)}] {symbol} 失败：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    finally:
        bs.logout()
    print(f"完成：{len(symbols)} 只 · ok={ok} skip={skipped} fail={failed} · {time.time()-started:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
