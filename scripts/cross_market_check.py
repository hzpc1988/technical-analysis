#!/usr/bin/env python3
"""多周期 / 跨市场一致性检查（第 2 项）。

检查内容：
1. 同一份日线按「每 n 根一根」合成后，引擎/背离仍可计算且不越界（1/4/16/64 根）；
2. 无未来函数：截断重算的 active 前缀与全量一致；
3. 方向值域只允许 {−1,0,1}，背离读数结构完整；
4. 股票 / 指数 / ETF / 港股 / 美股同套代码跑通（能取到数据时）。

输出：``reports/validation/cross_market.json`` + ``.md``。
边界：腾讯日线可合成周/月/多日；分钟级不在本期数据能力内（接口预留）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.data.feed import DataFeed  # noqa: E402
from tas.engine import divergence  # noqa: E402
from tas.engine.fenxingbiduanshi import direction, lines_by_base  # noqa: E402
from tas.engine.resample import to_bars  # noqa: E402

DEFAULT_FRAMES = (1, 4, 16, 64)


def check_frame(frame: pd.DataFrame, *, N: float = 1.0, truncate_tail: int = 8) -> Dict[str, Any]:
    """对单个周期帧做结构/值域/无未来函数检查。"""
    close = frame["close"].to_numpy(dtype=float)
    result: Dict[str, Any] = {
        "bars": int(close.size),
        "start": str(frame.index[0]) if len(frame) else "",
        "end": str(frame.index[-1]) if len(frame) else "",
        "checks": {},
        "divergence": {},
        "ok": True,
    }
    issues: List[str] = []
    if close.size < 8:
        issues.append(f"样本过短：{close.size} 根")
    # 方向值域
    bad_direction = False
    for base in (1, 2, 4, 8):
        f, m, s = lines_by_base(close, base, N=N)
        d = direction(f, m, s)
        if not np.all(np.isin(d[np.isfinite(d)], (-1, 0, 1))):
            bad_direction = True
    result["checks"]["direction_domain"] = not bad_direction
    if bad_direction:
        issues.append("方向值域出现 −1/0/1 之外的值")
    # 背离结构 + 无未来函数（截断尾部）
    try:
        full = divergence.series(close, N=N)
        analysis = divergence.analyze(frame, N=N)
        result["divergence"] = {
            "levels": len(analysis.get("levels") or {}),
            "active": analysis.get("active") or [],
            "status_counts": _count_status(analysis.get("levels") or {}),
            "warmup_ok": all((analysis.get("warmup_bars") or {}).get(group, 0) <= close.size + 4 for group in ("1N", "4N", "16N", "64N")),
        }
        if len(close) > truncate_tail + 10:
            part = divergence.series(close[:-truncate_tail], N=N)
            kept = len(close) - truncate_tail
            truncation_ok = all(
                np.array_equal(full[name]["active"][:kept], part[name]["active"])
                for name in full
                if name in part
            )
        else:
            truncation_ok = True
        result["checks"]["no_future_function"] = bool(truncation_ok)
        if not truncation_ok:
            issues.append("截断重算与全量不一致（疑似未来函数）")
    except Exception as exc:  # noqa: BLE001 - 检查脚本要报告而不是崩
        result["checks"]["divergence"] = False
        issues.append(f"背离计算异常：{type(exc).__name__}: {exc}")
    result["issues"] = issues
    result["ok"] = not issues
    return result


def _count_status(levels: Dict[str, Any]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for item in levels.values():
        if not isinstance(item, dict):
            continue
        key = str(item.get("status") or "unknown")
        counts[key] = counts.get(key, 0) + 1
    return counts


def run(
    symbols: Sequence[str],
    *,
    start: str = "2018-01-01",
    frames: Sequence[int] = DEFAULT_FRAMES,
    offline: bool = False,
    synthetic: bool = False,
    cache_dir: Optional[str] = None,
    out_dir: str = "reports/validation",
) -> Dict[str, Any]:
    feed = DataFeed(cache_dir=cache_dir, offline=offline, synthetic=synthetic)
    rows: List[Dict[str, Any]] = []
    failures: List[Dict[str, str]] = []
    for symbol in symbols:
        try:
            bar = feed.fetch(symbol, start=start)
            daily = bar.frame.copy()
            for n in frames:
                frame = to_bars(daily, int(n)) if int(n) > 1 else daily
                check = check_frame(frame)
                rows.append({"symbol": str(symbol), "source": bar.source, "frame": int(n), **check})
            print(f"[OK] {symbol}：{bar.source} {len(daily)} 根，检查 {len(frames)} 个周期")
        except Exception as exc:  # noqa: BLE001
            failures.append({"symbol": str(symbol), "error": f"{type(exc).__name__}: {exc}"[:300]})
            print(f"[失败] {symbol}：{type(exc).__name__}: {exc}", file=sys.stderr)
    summary = {
        "schema": 1,
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "symbols": list(symbols),
        "frames": [int(x) for x in frames],
        "modes": {"offline": offline, "synthetic": synthetic},
        "rows": rows,
        "failures": failures,
        "summary": {
            "checked": len(rows),
            "ok": sum(1 for row in rows if row.get("ok")),
            "failed_checks": [f"{row['symbol']}@{row['frame']}" for row in rows if not row.get("ok")],
            "note": "分钟级周期不在本期数据能力内；日线合成周期已检查。",
        },
    }
    out = ROOT / out_dir
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "cross_market.json"
    md_path = out / "cross_market.md"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md: List[str] = [
        "# 多周期 / 跨市场一致性检查",
        "",
        f"- 生成：{summary['generated_at']}",
        f"- 标的：{', '.join(symbols)}",
        f"- 周期（每 n 根合成）：{', '.join(str(x) for x in frames)}",
        "",
        "| 标的 | 周期 | 根数 | 方向值域 | 无未来函数 | 背离档位 | 状态 |",
        "|---|---:|---:|---|---:|---:|---|",
    ]
    for row in rows:
        md.append(
            f"| {row['symbol']} | {row['frame']} | {row['bars']} | "
            f"{'✓' if row['checks'].get('direction_domain') else '✗'} | "
            f"{'✓' if row['checks'].get('no_future_function') else '✗'} | "
            f"{row['divergence'].get('levels', '')} | {'✓' if row.get('ok') else '✗'} |"
        )
    if failures:
        md += ["", "## 失败标的", *[f"- {item['symbol']}：{item['error']}" for item in failures]]
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    summary["outputs"] = {"json": str(json_path.relative_to(ROOT)), "md": str(md_path.relative_to(ROOT))}
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cross_market_check", description="多周期/跨市场一致性检查")
    parser.add_argument("--symbols", nargs="+", default=["sh600519", "sh000001", "510300"])
    parser.add_argument("--start", default="2018-01-01")
    parser.add_argument("--frames", default="1,4,16,64", help="每 n 根合成一个周期，逗号分隔")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--out-dir", default="reports/validation")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    frames = tuple(int(x) for x in str(args.frames).split(",") if x.strip())
    summary = run(
        args.symbols,
        start=args.start,
        frames=frames,
        offline=args.offline,
        synthetic=args.synthetic,
        cache_dir=args.cache_dir,
        out_dir=args.out_dir,
    )
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"[完成] 检查 {summary['summary']['checked']} 组，通过 {summary['summary']['ok']}，失败 {len(summary['failures'])} 标的")
        print(f"       输出：{summary['outputs']['json']} / {summary['outputs']['md']}")
    return 0 if summary["summary"]["ok"] == summary["summary"]["checked"] and not summary["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
