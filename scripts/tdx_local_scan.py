#!/usr/bin/env python3
"""通达信本地日线 → 全 A 条件1扫描（无需联网）。

数据来源：通达信安装目录 vipdoc/*/lday/*.day（原始不复权），
权息来自 T0002/hq_cache/gbbq；用 tdxdata.adjust_bars 计算前复权。

- 只读本地文件，不访问网络；
- 覆盖沪深 A 股（通达信本地已下载的范围；北交所若未下载则不包含）；
- 需要第三方包 tdxdata（已在 _deps 安装）。
"""
from __future__ import annotations

import argparse
import csv
import json
import struct
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

if __name__ == "__main__":
    _repo_root = Path(__file__).resolve().parents[1]
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(_repo_root)

import numpy as np

from scripts._atomic import write_json_atomic, write_text_atomic  # noqa: E402
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.engine.condition import MIN_BARS_FOR_ANY_GROUP, evaluate_close  # noqa: E402


def parse_day(path: Path) -> List[Dict[str, Any]]:
    raw = path.read_bytes()
    bars: List[Dict[str, Any]] = []
    for offset in range(0, len(raw) - 31, 32):
        date, op, hi, lo, cl, amount, volume, _ = struct.unpack("<IIIIIfII", raw[offset:offset + 32])
        if date < 19900101 or cl <= 0:
            continue
        bars.append({
            "datetime": str(date),
            "open": op / 100.0,
            "high": hi / 100.0,
            "low": lo / 100.0,
            "close": cl / 100.0,
            "volume": float(volume),
        })
    return bars


def _stock_symbol(stem: str) -> Optional[str]:
    s = stem.lower()
    if len(s) != 8:
        return None
    if s.startswith(("sh6", "sz0", "sz3")):
        return s
    if s.startswith("bj"):
        code = s[2:]
        # 北交所股票：4/8/92 开头；899xxx 是北证指数，排除
        if code.startswith(("4", "8", "92")) and not code.startswith("899"):
            return s
    return None


def build_events(gbbq_path: Path) -> Dict[str, List[Dict[str, Any]]]:
    import tdxdata

    records = tdxdata.read_gbbq(path=str(gbbq_path), use_cache=True)
    by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in records:
        if record.get("category") == 1:
            by_code[str(record.get("code"))].append(record)
    for code in by_code:
        by_code[code].sort(key=lambda item: int(item.get("date") or 0))
    return by_code


def scan(tdx_root: Path, *, limit: int = 0, offset: int = 0, symbols_file: Optional[Path] = None, as_of: str = "") -> Dict[str, Any]:
    import tdxdata

    events = build_events(tdx_root / "T0002" / "hq_cache" / "gbbq")
    files: List[Path] = []
    for market, pattern in (
        ("sh", "sh6*.day"), ("sh", "sh68*.day"),
        ("sz", "sz0*.day"), ("sz", "sz3*.day"),
        ("bj", "bj*.day"),
    ):
        files.extend(sorted((tdx_root / "vipdoc" / market / "lday").glob(pattern)))
    unique = {}
    for path in files:
        symbol = _stock_symbol(path.stem)
        if symbol:
            unique[symbol] = path
    paths = sorted(unique.items())
    if symbols_file:
        wanted = {
            line.strip().lower()
            for line in Path(symbols_file).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        paths = [(symbol, path) for symbol, path in paths if symbol.lower() in wanted]
    if offset < 0:
        raise ValueError("offset 不能为负")
    if offset:
        paths = paths[offset:]
    if limit:
        paths = paths[:limit]
    rows: List[Dict[str, Any]] = []
    started = time.time()
    for index, (symbol, path) in enumerate(paths, 1):
        bars = parse_day(path)
        if as_of:
            bars = [bar for bar in bars if str(bar["datetime"]) <= as_of]
        if len(bars) < MIN_BARS_FOR_ANY_GROUP:
            continue
        code = symbol[2:]
        code_events = events.get(code, [])
        if as_of:
            code_events = [e for e in code_events if str(e.get("date") or "") <= as_of]
        adjusted = tdxdata.adjust_bars(
            bars, code_events, mode="qfq",
            price_keys=("open", "high", "low", "close"), ndigits=4,
        )
        if as_of:
            adjusted = [bar for bar in adjusted if str(bar["datetime"]) <= as_of]
        closes = np.asarray([bar["close"] for bar in adjusted], dtype=float)
        lows = np.asarray([bar["low"] for bar in adjusted], dtype=float)
        condition = evaluate_close(closes, low=lows)
        rows.append({
            "symbol": symbol,
            "bars": len(bars),
            "data_first_date": bars[0]["datetime"],
            "data_last_date": bars[-1]["datetime"],
            "condition": condition,
        })
        if index % 500 == 0:
            print(f"[{index}/{len(paths)}] {time.time()-started:.0f}s", flush=True)
    hits = [row for row in rows if row["condition"]["any"]]
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "meta": __import__("tas.build_info", fromlist=["output_meta"]).output_meta(mode="local_tdx", as_of=str(as_of), data_sources=["tdx"]),
        "source": "tdx-local",
        "tdx_root": str(tdx_root),
        "condition": "三组任一组：势上+次势上+段下+新DBL（向下笔当根大/小DBL；向上笔当前向上笔之前最近向下笔最后K线大DBL）",
        "as_of": as_of,
        "requested": len(paths),
        "analyzed": len(rows),
        "hit_count": len(hits),
        "hits": hits,
        "elapsed_s": round(time.time() - started, 1),
    }


def write_outputs(result: Dict[str, Any], out_dir: Path) -> Dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "scan_condition.json"
    write_json_atomic(json_path, result)
    write_json_atomic(json_path.parent / "meta.json", result["meta"])
    csv_path = out_dir / "scan_condition.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["代码", "命中组", "数据截止", "K线数"])
        for row in result["hits"]:
            writer.writerow([row["symbol"], "、".join(row["condition"]["matched_groups"]), row["data_last_date"], row["bars"]])
    md_path = out_dir / "scan_condition.md"
    lines = [
        "# 全 A 条件1选股 · 通达信本地日线",
        "",
        f"- 生成时间：{result['generated_at']}",
        f"- 分析：{result['analyzed']} 只 · 命中 **{result['hit_count']}**",
        "",
        "| 代码 | 命中组 | 数据截止 |",
        "|---|---|---|",
    ]
    for row in result["hits"]:
        lines.append(f"| {row['symbol']} | {'、'.join(row['condition']['matched_groups'])} | {row['data_last_date']} |")
    lines += ["", "口径：三组任一（势上+次势上+段下+新DBL）；本地前复权；不评分、不构成投资建议。"]
    write_text_atomic(md_path, "\n".join(lines).rstrip() + "\n")
    return {"json": str(json_path), "csv": str(csv_path), "md": str(md_path)}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="tdx_local_scan", description="通达信本地数据全A条件扫描")
    parser.add_argument("--tdx-root", default=r"D:\app\new_tdx64")
    parser.add_argument("--out-dir", default="reports/scan_all_a_tdx")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--offset", type=int, default=0, help="从第 N 只开始（分片并行用）")
    parser.add_argument("--symbols-file", default="", help="只扫描文件中的代码（每行一个）")
    parser.add_argument("--as-of", default="", help="截止交易日 YYYYMMDD（含）；默认最新")
    args = parser.parse_args(argv)
    root = Path(args.tdx_root)
    if not (root / "vipdoc").is_dir():
        print(f"[错误] 通达信目录不存在：{root}", file=sys.stderr)
        return 2
    try:
        result = scan(root, limit=args.limit, offset=args.offset,
                      symbols_file=Path(args.symbols_file) if args.symbols_file else None,
                      as_of=args.as_of)
    except ImportError as exc:
        print("[错误] 缺少 tdxdata；请安装 tdxdata", file=sys.stderr)
        return 1
    outputs = write_outputs(result, Path(args.out_dir))
    print(f"分析 {result['analyzed']} 只 · 命中 {result['hit_count']} · {result['elapsed_s']}s")
    for row in result["hits"][:40]:
        print(f"  {row['symbol']}：{'、'.join(row['condition']['matched_groups'])}")
    for name, path in outputs.items():
        print(f"[输出] {name}: {path}")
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
