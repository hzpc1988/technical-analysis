#!/usr/bin/env python3
"""背离统计有效性验证（第 1 项）：事件研究 + 样本外 + 多重检验修正。

用法::

    python scripts/validate_divergence.py --synthetic          # 离线合成（验证链路）
    python scripts/validate_divergence.py --symbols 600519 sh000001 510300
    python scripts/validate_divergence.py --symbols 600519 --start 2018-01-01 --offline

输出：``reports/validation/divergence_event_study.json`` + ``.md``。

定位：统计描述，不是买卖建议、不是收益承诺。方法与边界见 `定义/三个技术条件口径.md`。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.data.feed import DataFeed  # noqa: E402
from tas.validation.event_study import DEFAULT_HORIZONS, event_study, summarize_event_study  # noqa: E402


def parse_horizons(text: str) -> tuple[int, ...]:
    values = tuple(int(x) for x in str(text).replace("，", ",").split(",") if x.strip())
    if not values or min(values) < 1:
        raise argparse.ArgumentTypeError("--horizons 必须是正整数，如 1,3,5,10,20")
    return values


def aggregate(results: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """跨标的汇总：按 horizon 把各标的 pooled 事件收益再汇总（等权标的，非按根数）。"""
    horizons = sorted({h for item in results for h in item.get("horizons", [])})
    out: Dict[str, Any] = {"symbols": len(results), "by_horizon": {}, "failed": 0}
    for h in horizons:
        means: List[float] = []
        totals = 0
        for item in results:
            pooled = (item.get("pooled") or {}).get(str(h)) or {}
            if pooled.get("mean") is not None and pooled.get("n"):
                means.append(float(pooled["mean"]))
                totals += int(pooled["n"])
        if means:
            out["by_horizon"][str(h)] = {
                "symbols_with_events": len(means),
                "total_event_samples": totals,
                "mean_of_symbol_means": round(sum(means) / len(means), 6),
            }
    return out


def run(
    symbols: Sequence[str],
    *,
    start: str = "2018-01-01",
    end: Optional[str] = None,
    offline: bool = False,
    synthetic: bool = False,
    cache_dir: Optional[str] = None,
    horizons: Sequence[int] = DEFAULT_HORIZONS,
    out_dir: str = "reports/validation",
) -> Dict[str, Any]:
    feed = DataFeed(cache_dir=cache_dir, offline=offline, synthetic=synthetic, verbose=False)
    results: List[Dict[str, Any]] = []
    failures: List[Dict[str, str]] = []
    for symbol in symbols:
        try:
            bar = feed.fetch(symbol, start=start, end=end)
            frame = bar.frame.copy()
            frame.attrs["symbol"] = str(symbol)
            result = event_study(frame, horizons=horizons)
            result["source"] = bar.source
            result["last_date"] = bar.last_date
            results.append(result)
            print(f"[OK] {symbol}：{bar.source} {len(frame)} 根，事件档位 {len(result.get('events') or {})}")
        except Exception as exc:  # noqa: BLE001 - 单标的失败不拖垮整批
            failures.append({"symbol": str(symbol), "error": f"{type(exc).__name__}: {exc}"[:300]})
            print(f"[失败] {symbol}：{type(exc).__name__}: {exc}", file=sys.stderr)
    summary = {
        "schema": 1,
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "start": start,
        "end": end,
        "modes": {"offline": offline, "synthetic": synthetic},
        "symbols": list(symbols),
        "results": results,
        "failures": failures,
        "aggregate": aggregate(results),
        "disclaimer": "历史统计描述，不是买卖建议；事件可能相关，Bonferroni 不修正相关性；样本量小的结论不可靠。",
    }
    out = (ROOT / out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "divergence_event_study.json"
    md_path = out / "divergence_event_study.md"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md: List[str] = [
        "# 背离统计有效性验证",
        "",
        f"- 生成：{summary['generated_at']}",
        f"- 模式：{'合成数据' if synthetic else ('离线/缓存' if offline else '在线数据')}",
        f"- 标的：{', '.join(symbols)}",
        f"- 口径：事件研究（前向收益、非重叠采样、同标的全样本基准、70/30 样本外、Bonferroni）",
        "",
        "> " + summary["disclaimer"],
        "",
    ]
    for item in results:
        md.append(summarize_event_study(item))
        md.append("")
    if failures:
        md.append("## 失败标的")
        for item in failures:
            md.append(f"- {item['symbol']}：{item['error']}")
        md.append("")
    md.append("## 跨标的汇总（按 horizon）")
    md.append("| h | 有事件标的数 | 事件样本合计 | 标的均值再平均 |")
    md.append("|---:|---:|---:|---:|")
    for h, item in (summary["aggregate"].get("by_horizon") or {}).items():
        md.append(f"| {h} | {item['symbols_with_events']} | {item['total_event_samples']} | {item['mean_of_symbol_means']} |")
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    summary["outputs"] = {"json": str(json_path.relative_to(ROOT)), "md": str(md_path.relative_to(ROOT))}
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="validate_divergence", description="背离事件研究/统计有效性验证")
    parser.add_argument("--symbols", nargs="+", default=["sh600519", "sh000001", "510300"], help="标的列表")
    parser.add_argument("--start", default="2018-01-01")
    parser.add_argument("--end", default=None)
    parser.add_argument("--offline", action="store_true", help="只用本地缓存")
    parser.add_argument("--synthetic", action="store_true", help="合成数据（离线验证链路）")
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--horizons", type=parse_horizons, default=DEFAULT_HORIZONS)
    parser.add_argument("--out-dir", default="reports/validation")
    parser.add_argument("--json", action="store_true", help="只打印 JSON 摘要")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    args = build_parser().parse_args(argv)
    summary = run(
        args.symbols,
        start=args.start,
        end=args.end,
        offline=args.offline,
        synthetic=args.synthetic,
        cache_dir=args.cache_dir,
        horizons=args.horizons,
        out_dir=args.out_dir,
    )
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"[完成] 验证 {len(summary['results'])} 个标的，失败 {len(summary['failures'])} 个")
        print(f"       输出：{summary['outputs']['json']} / {summary['outputs']['md']}")
        for h, item in (summary["aggregate"].get("by_horizon") or {}).items():
            print(f"       h={h}: {item['symbols_with_events']} 标的 / {item['total_event_samples']} 事件样本 / 均值再平均 {item['mean_of_symbol_means']}")
    return 0 if summary["results"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
