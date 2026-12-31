#!/usr/bin/env python3
"""条件扫描器 · 条件1：三组任一组「势上 + 次势上 + 段下 + 新 DBL」。

口径（第1/2/3组分别判断，任一组命中即入选；基础六条件不变）::

    第1组：64N上+JX64、32N上+JX32、16N下；
           4N向下：当根DBL_4N + 1N向下 + 当根DBL_1N；
           4N向上：当前向上笔之前最近向下笔的最后一根K线DBL_4N + 1N向下。
    第2组：8N/2N 同理，DBL_8N / DBL_2N。
    第3组：16N/4N 同理，DBL_16N / DBL_4N。

原三组另含「势↑段↓」基础限制：当前向下段不是锚级别向上以来第一段时，比较前两段同级别向上的段末 SUM_DEV，并要求当前向下段低点高于前一次向下段低点。

另含新增「势上段上向下笔」三组：新第1/2/3组，分别以 16N/32N/64N 为锚，
按情形1（大笔向下+DBL）或情形2（前一大笔向下为首次+小级别第一次向下）判断。

不做评分、不做收益预测；只输出「命中/未命中 + 证据」。

用法::

    python scripts/scan_condition.py --symbols 600519 601318 601899
    python scripts/scan_condition.py --universe a_share.csv --limit 100
    python scripts/scan_condition.py --universe a_share.txt --out-dir reports/scan_today

股票池文件：每行一个代码/名称（# 注释），或 CSV 第一列；也接受 JSON 数组。
全 A 扫描时建议先本地缓存/限速，脚本按顺序取数，避免并发触发供应方限流。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from scripts._atomic import write_csv_atomic, write_json_atomic, write_text_atomic  # noqa: E402
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.cli import _fetch_with_history  # noqa: E402
from tas.data.eastmoney import fetch_cn_a_share_list  # noqa: E402
from tas.data.feed import DataFeed  # noqa: E402
from tas.engine.condition import MIN_BARS_FOR_ALL_GROUPS, evaluate_close  # noqa: E402
from tas.skill.resolve import resolve_instrument  # noqa: E402

#: 三组 → 该组“笔”对应的背离档位（第1组笔=4N，第2组=8N，第3组=16N）。
GROUP_LEVELS: Tuple[Tuple[str, str], ...] = (
    ("第1组", "DBL_4N"),
    ("第2组", "DBL_8N"),
    ("第3组", "DBL_16N"),
)
NEW_GROUP_LEVELS: Tuple[Tuple[str, str, int, int, int], ...] = (
    ("新第1组", "DBL_1N", 64, 32, 16),
    ("新第2组", "DBL_2N", 128, 64, 32),
    ("新第3组", "DBL_4N", 256, 128, 64),
)
MIN_BARS_FOR_THIRD_GROUP = MIN_BARS_FOR_ALL_GROUPS


def load_universe(path: Optional[str]) -> List[str]:
    """读股票池：TXT/CSV/JSON；空路径返回空列表。"""
    if not path:
        return []
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"股票池文件不存在：{target}")
    text = target.read_text(encoding="utf-8-sig")
    stripped = text.strip()
    if not stripped:
        return []
    if stripped.startswith("[") or stripped.startswith("{"):
        data = json.loads(stripped)
        if isinstance(data, dict):
            data = data.get("instruments") or data.get("symbols") or data.get("items") or []
        out: List[str] = []
        for item in data:
            if isinstance(item, dict):
                value = item.get("symbol") or item.get("code") or item.get("name")
            else:
                value = item
            if value:
                out.append(str(value).strip())
        return out
    out = []
    for index, line in enumerate(text.splitlines()):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "," in line or "\t" in line:
            line = line.replace("\t", ",").split(",", 1)[0].strip()
        if index == 0 and line.lower() in {"代码", "symbol", "code", "名称", "name"}:
            continue
        out.append(line)
    return list(dict.fromkeys(out))


def evaluate_condition(readings: Dict[str, Any]) -> Dict[str, Any]:
    """三组任一命中：返回每组的势/段/背离判断与最终命中组。"""
    groups = readings.get("groups") if isinstance(readings.get("groups"), dict) else {}
    divergences = readings.get("divergences") if isinstance(readings.get("divergences"), dict) else {}
    div_levels = divergences.get("levels") if isinstance(divergences.get("levels"), dict) else {}
    alignment = readings.get("ma_alignment") if isinstance(readings.get("ma_alignment"), dict) else {}
    align_levels = alignment.get("levels") if isinstance(alignment.get("levels"), dict) else {}
    base_dirs = readings.get("base_directions") if isinstance(readings.get("base_directions"), dict) else {}
    dbl_condition = readings.get("dbl_condition") if isinstance(readings.get("dbl_condition"), dict) else {}
    extra_specs = {"第1组": (64, 32), "第2组": (128, 64), "第3组": (256, 128)}
    details: Dict[str, Dict[str, Any]] = {}
    matched: List[str] = []

    def jx_active(base: int) -> bool:
        item = align_levels.get(f"JX_{base}N") if isinstance(align_levels.get(f"JX_{base}N"), dict) else {}
        return bool(item.get("active"))

    for group, dbl_name in GROUP_LEVELS:
        item = groups.get(group) if isinstance(groups.get(group), dict) else {}
        levels = item.get("levels") if isinstance(item.get("levels"), dict) else {}
        shi = levels.get("势") if isinstance(levels.get("势"), dict) else {}
        duan = levels.get("段") if isinstance(levels.get("段"), dict) else {}
        dbl = div_levels.get(dbl_name) if isinstance(div_levels.get(dbl_name), dict) else {}
        shi_up = int(shi.get("direction") or 0) == 1
        duan_down = int(duan.get("direction") or 0) == -1
        dbl_active = bool(dbl.get("active"))
        pre = dbl_condition.get(group) if isinstance(dbl_condition.get(group), dict) else {}
        if pre:
            dbl_hit = bool(pre.get("dbL_hit"))
            big_base = int(pre.get("big_base") or 0)
            small_base = int(pre.get("small_base") or 0)
            big_dir = int(pre.get("big_dir") or 0)
            small_dir = int(pre.get("small_dir") or 0)
            big_dbl_now = bool(pre.get("big_dbl_now"))
            small_dbl_now = bool(pre.get("small_dbl_now"))
            turn_bar = pre.get("turn_bar")
            turn_dbl = bool(pre.get("turn_dbl"))
            restriction_ok = pre.get("restriction_ok") is True
            restriction_reason = str(pre.get("restriction_reason") or "")
        else:
            # 兼容只传 readings 的离线单测；生产完整维度会带 dbl_condition。
            # 缺少完整快速条件时不能退回旧口径放行，按 fail-closed 处理。
            dbl_hit = False
            big_base = small_base = 0
            big_dir = small_dir = 0
            big_dbl_now = False
            small_dbl_now = False
            turn_bar = None
            turn_dbl = False
            restriction_ok = False
            restriction_reason = "missing_dbl_condition"
        high, low = extra_specs[group]
        jx_high = jx_active(high)
        low_up = int(base_dirs.get(str(low)) or 0) == 1
        jx_low = jx_active(low)
        extra_hit = bool(jx_high and low_up and jx_low)
        hit = bool(shi_up and duan_down and dbl_hit and extra_hit and restriction_ok)
        details[group] = {
            "group_label": str(item.get("label") or group),
            "势方向": int(shi.get("direction") or 0),
            "段方向": int(duan.get("direction") or 0),
            "shi_up": shi_up,
            "duan_down": duan_down,
            "dbL_level": dbl_name,
            "dbL_active": dbl_active,
            "dbL_hit": dbl_hit,
            "big_base": big_base,
            "small_base": small_base,
            "big_dir": big_dir,
            "small_dir": small_dir,
            "big_dbl_now": big_dbl_now,
            "small_dbl_now": small_dbl_now,
            "turn_bar": turn_bar,
            "turn_dbl": turn_dbl,
            "dbL_status": str(dbl.get("status") or ""),
            "jx_high": jx_high,
            "low_base": low,
            "low_up": low_up,
            "jx_low": jx_low,
            "extra_hit": extra_hit,
            "group_status": str(item.get("status") or ""),
            "invalid_levels": list(item.get("invalid_levels") or []),
            "hit": hit,
        }
        if hit:
            matched.append(group)

    # 新增「势上段上向下笔」：没有预计算 dbl_condition 时保留该组但不命中，
    # 不静默删除；生产完整链路由 evaluate_close 从K线算 DBL。
    for group, dbl_name, high, low, anchor in NEW_GROUP_LEVELS:
        pre = dbl_condition.get(group) if isinstance(dbl_condition.get(group), dict) else {}
        high_up = int(base_dirs.get(str(high)) or 0) == 1
        low_up = int(base_dirs.get(str(low)) or 0) == 1
        anchor_up = int(base_dirs.get(str(anchor)) or 0) == 1
        jx_high = jx_active(high)
        jx_low = jx_active(low)
        base_hit = bool(high_up and low_up and anchor_up and jx_high and jx_low)
        hit = bool(base_hit and pre.get("hit"))
        details[group] = {
            "group_label": str(pre.get("group_label") or group),
            "势方向": int(pre.get("high_dir") or 0),
            "段方向": int(pre.get("low_dir") or 0),
            "anchor_up": anchor_up,
            "base_hit": base_hit,
            "big_base": int(pre.get("big_base") or 0),
            "small_base": int(pre.get("small_base") or 0),
            "big_dir": int(pre.get("big_dir") or 0),
            "small_dir": int(pre.get("small_dir") or 0),
            "dbL_level": dbl_name,
            "big_dbl_now": bool(pre.get("big_dbl_now")),
            "small_dbl_now": bool(pre.get("small_dbl_now")),
            "first_big_start": pre.get("first_big_start"),
            "first_big_end": pre.get("first_big_end"),
            "first_big_ok": bool(pre.get("first_big_ok")),
            "prev_is_first": bool(pre.get("prev_is_first")),
            "first_small_start": pre.get("first_small_start"),
            "first_small_end": pre.get("first_small_end"),
            "first_small_ok": bool(pre.get("first_small_ok")),
            "case1_hit": bool(pre.get("case1_hit")),
            "case2_hit": bool(pre.get("case2_hit")),
            "case": str(pre.get("case") or ""),
            "jx_high": jx_high,
            "low_base": low,
            "low_up": low_up,
            "jx_low": jx_low,
            "extra_hit": bool(jx_high and low_up and jx_low),
            "hit": hit,
        }
        if hit:
            matched.append(group)
    return {
        "any": bool(matched),
        "matched_groups": matched,
        "groups": details,
        "new_any": any(g.startswith("新") for g in matched),
        "new_matched_groups": [g for g in matched if g.startswith("新")],
    }


def _scan_one(feed: DataFeed, dimension: Any, symbol: str, *, start: str, as_of: Optional[str]) -> Dict[str, Any]:
    instrument = resolve_instrument(symbol, use_network=False)
    bars = _fetch_with_history(feed, instrument, start, None, as_of, min_bars=MIN_BARS_FOR_THIRD_GROUP)
    condition = evaluate_close(
        bars.frame["close"].to_numpy(dtype=float),
        low=bars.frame["low"].to_numpy(dtype=float),
    )
    return {
        "symbol": instrument.symbol,
        "name": instrument.name,
        "market": instrument.market.value,
        "kind": instrument.kind.value,
        "data_last_date": bars.last_date,
        "bars": len(bars.frame),
        "data_source": bars.source,
        "mode": "fast",
        "condition": condition,
    }


def _write_outputs(rows: Sequence[Dict[str, Any]], errors: Sequence[Dict[str, Any]], *, out_dir: Path, args: argparse.Namespace) -> Dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    hits = [row for row in rows if row["condition"]["any"]]
    as_of = max((str(row.get("data_last_date") or "") for row in rows), default="")
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "meta": {**__import__("tas.build_info", fromlist=["output_meta"]).output_meta(mode="local_scan", as_of=as_of, data_sources=["local"]), "status": __import__("tas.build_info", fromlist=["data_status"]).data_status(errors=len(errors), empty=not hits, rows=len(hits))},
        "condition": "三组任一组：势上 + 次势上 + 段下 + 新DBL（向下笔：当根大/小DBL；向上笔：当前向上笔之前最近向下笔最后K线大DBL）",
        "group_mode": "any",
        "groups": [{"group": group, "dbl_level": dbl} for group, dbl in GROUP_LEVELS],
        "requested": len(rows) + len(errors),
        "analyzed": len(rows),
        "hit_count": len(hits),
        "errors": list(errors),
        "hits": hits,
        "all_rows": list(rows),
        "disclaimer": "只做技术条件命中，不做评分/收益预测，不构成投资建议。",
    }
    json_path = out_dir / "scan_condition.json"
    write_json_atomic(json_path, payload)
    write_json_atomic(out_dir / "meta.json", payload["meta"])

    csv_path = out_dir / "scan_condition.csv"
    csv_rows = []
    for row in hits:
        csv_rows.append([
            row["symbol"], row["name"], row["market"], "、".join(row["condition"]["matched_groups"]),
            row.get("data_last_date", ""), row.get("bars", 0), row.get("mode", ""),
        ])
    write_csv_atomic(csv_path, csv_rows, header=["代码", "名称", "市场", "命中的组", "数据截止", "K线数", "模式"])
    lines = [
        "# 条件扫描 · 三组任一组：势上 + 次势上 + 段下 + 新DBL",
        "",
        f"- 生成时间：{payload['generated_at']}",
        f"- 标的数：{payload['requested']}（成功 {payload['analyzed']}，失败 {len(errors)}）",
        f"- 命中：**{len(hits)}**",
        "",
        "| 代码 | 名称 | 命中组 | 数据截止 |",
        "|---|---|---|---|",
    ]
    for row in hits:
        lines.append(f"| {row['symbol']} | {row['name']} | {'、'.join(row['condition']['matched_groups'])} | {row['data_last_date']} |")
    if not hits:
        lines.append("| — | 无命中 | — | — |")
    lines.extend([
        "",
        "口径：",
        "- 第1组：64N上+JX64、32N上+JX32、16N下；4N向下看当根DBL_4N/DBL_1N，4N向上看当前向上笔之前最近向下笔最后K线DBL_4N",
        "- 第2组：128N上+JX128、64N上+JX64、32N下；8N向下看当根DBL_8N/DBL_2N，8N向上看当前向上笔之前最近向下笔最后K线DBL_8N",
        "- 第3组：256N上+JX256、128N上+JX128、64N下；16N向下看当根DBL_16N/DBL_4N，16N向上看当前向上笔之前最近向下笔最后K线DBL_16N",
        "- 三组任一组命中即入选；不评分、不预测收益、不构成投资建议。",
    ])
    write_text_atomic(md_path, "\n".join(lines).rstrip() + "\n")
    return {"json": str(json_path), "csv": str(csv_path), "md": str(md_path)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scan_condition", description="条件扫描：三组任一组 势上+次势上+段下+新DBL")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--symbols", nargs="+", help="直接给代码/名称，如 600519 601318")
    source.add_argument("--universe", help="股票池文件：TXT/CSV/JSON")
    source.add_argument("--all-a", action="store_true", help="全 A 列表（东方财富，缓存到 reports/all_a_universe.txt）")
    parser.add_argument("--refresh-universe", action="store_true", help="强制刷新全A列表缓存")
    parser.add_argument("--all-a-cache", default="reports/all_a_universe.txt", help="全 A 列表缓存文件")
    parser.add_argument("--source", choices=["auto", "eastmoney", "tencent"], default="auto", help="行情源；auto=腾讯(快)，eastmoney=长历史，all-a 自动用 eastmoney")
    parser.add_argument("--limit", type=int, default=0, help="最多扫描多少只（0=不限）")
    parser.add_argument("--start", default="2018-01-01", help="取数起始日")
    parser.add_argument("--as-of", default=None, help="PIT 截止日")
    parser.add_argument("--out-dir", default="reports/scan_condition", help="输出目录")
    parser.add_argument("--offline", action="store_true", help="只用缓存/本地数据")
    parser.add_argument("--local-data", default=None, help="本地行情目录（优先读取，用于批量扫描）")
    parser.add_argument("--workers", type=int, default=1, help="并发取数线程数（默认1；全A可试4~8，过高会被限流）")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.symbols:
        symbols = list(dict.fromkeys(str(s).strip() for s in args.symbols if str(s).strip()))
    elif args.all_a:
        cache = Path(args.all_a_cache)
        if cache.exists() and not args.refresh_universe:
            symbols = load_universe(str(cache))
            print(f"[全A] 使用缓存：{cache}（{len(symbols)} 只）", flush=True)
        else:
            print("[全A] 拉取东方财富全 A 列表……", flush=True)
            instruments = fetch_cn_a_share_list()
            symbols = [item.symbol for item in instruments]
            cache.parent.mkdir(parents=True, exist_ok=True)
            write_text_atomic(cache, "\n".join(symbols) + "\n")
            print(f"[全A] 已缓存 {len(symbols)} 只 → {cache}", flush=True)
    else:
        symbols = list(dict.fromkeys(load_universe(args.universe)))
    if args.limit and args.limit > 0:
        symbols = symbols[: args.limit]
    if not symbols:
        print("[错误] 股票池为空", file=sys.stderr)
        return 2

    use_eastmoney = bool(args.all_a or args.source == "eastmoney")
    feed = DataFeed(
        offline=bool(args.offline or args.local_data),
        local_dir=args.local_data,
        eastmoney=use_eastmoney,
    )
    dimension = None
    rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    started = time.time()
    workers = max(1, int(args.workers or 1))

    def run_one(symbol: str) -> Tuple[str, Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        try:
            return symbol, _scan_one(feed, dimension, symbol, start=args.start, as_of=args.as_of), None
        except Exception as exc:  # noqa: BLE001 - 单只失败不中断整批
            return symbol, None, {"symbol": symbol, "error": f"{type(exc).__name__}: {exc}"}

    if workers <= 1:
        for index, symbol in enumerate(symbols, 1):
            _, row, error = run_one(symbol)
            if error is not None:
                errors.append(error)
                print(f"[{index}/{len(symbols)}] {symbol} 错误：{error['error']}", file=sys.stderr, flush=True)
                continue
            assert row is not None
            rows.append(row)
            mark = "命中" if row["condition"]["any"] else "—"
            print(f"[{index}/{len(symbols)}] {row['symbol']} {row['name']} {mark}", flush=True)
    else:
        completed = 0
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(run_one, symbol): symbol for symbol in symbols}
            for future in as_completed(futures):
                completed += 1
                original, row, error = future.result()
                if error is not None:
                    errors.append(error)
                    print(f"[{completed}/{len(symbols)}] {error['symbol']} 错误：{error['error']}", file=sys.stderr, flush=True)
                    continue
                assert row is not None
                rows.append(row)
                mark = "命中" if row["condition"]["any"] else "—"
                print(f"[{completed}/{len(symbols)}] {row['symbol']} {row['name']} {mark}", flush=True)
        order = {symbol: index for index, symbol in enumerate(symbols)}
        rows.sort(key=lambda item: order.get(item["symbol"], 10**9))
    outputs = _write_outputs(rows, errors, out_dir=Path(args.out_dir), args=args)
    hits = [row for row in rows if row["condition"]["any"]]
    print(f"\n扫描完成：请求 {len(symbols)} · 成功 {len(rows)} · 命中 {len(hits)} · 失败 {len(errors)} · {time.time() - started:.1f}s")
    for row in hits:
        print(f"  {row['symbol']} {row['name']}：{'、'.join(row['condition']['matched_groups'])}")
    for name, path in outputs.items():
        print(f"[输出] {name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
