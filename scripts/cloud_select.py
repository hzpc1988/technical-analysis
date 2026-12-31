#!/usr/bin/env python3
"""云端选股：东财 DMSK 财务 + 腾讯/东财 K 线，完全不依赖本地通达信。

本地默认选股 unchanged；本脚本只用于 WorkBuddy/云端或本机外部源验证。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

if __name__ == "__main__":
    _repo_root = Path(__file__).resolve().parents[1]
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(_repo_root)

import numpy as np

from scripts._atomic import write_csv_atomic, write_json_atomic, write_text_atomic  # noqa: E402
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_current_records import (  # noqa: E402
    GROUP_DISPLAY,
    GROUP_META,
    GROUP_ORDER,
    NEW_GROUP_META,
    _branch_text,
    _new_branch_text,
    _tech_text,
    selection_sort_key,
)
from scripts.eastmoney_financial_periods import load_periods  # noqa: E402
from scripts.financial_display import display_single, display_ttm  # noqa: E402
from scripts.realtime_scan import _commit_staged  # noqa: E402
from scripts.selection_report import CSV_HEADER, build_csv_rows  # noqa: E402
from scripts.tdx_financial_screen_all import screen  # noqa: E402
from tas.engine.condition import MIN_BARS_FOR_ANY_GROUP, evaluate_close  # noqa: E402
from tas.data.long_history import fetch_long_history  # noqa: E402


def _date_text(value: str) -> str:
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if len(value) == 8 else value


def _group_rows(condition: Dict[str, Any], groups: List[str]) -> List[Dict[str, Any]]:
    rows = []
    for group in groups:
        is_new = group.startswith("新")
        high, low, duan, big, small = (NEW_GROUP_META if is_new else GROUP_META)[group]
        store = condition.get("new_groups") if is_new else condition.get("groups")
        detail = (store or {}).get(group) or {}
        branch = (
            _new_branch_text(group, duan, big, small, detail)
            if is_new else _branch_text(big, small, detail)
        )
        short, full = GROUP_DISPLAY.get(group, (group, group))
        rows.append({
            "group": group,
            "group_short": short,
            "group_full": full,
            "tech": _tech_text(high, low, duan, big, small, detail, new=is_new),
            "branch": branch,
        })
    return rows


CACHE_SCHEMA = 1


def _cache_load(cache_dir: Path, as_of: str) -> Dict[str, Any]:
    path = cache_dir / "bars.sqlite"
    out: Dict[str, Any] = {}
    if not path.exists():
        return out
    try:
        with sqlite3.connect(str(path)) as conn:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version != CACHE_SCHEMA:
                return {}
            for symbol, payload in conn.execute("SELECT symbol, payload FROM bars WHERE as_of=?", (as_of,)):
                try:
                    out[str(symbol)] = json.loads(payload)
                except ValueError:
                    continue
    except sqlite3.Error:
        return {}
    return out


def _cache_save(cache_dir: Path, as_of: str, bars: Dict[str, Any]) -> None:
    if not bars:
        return
    path = cache_dir / "bars.sqlite"
    with sqlite3.connect(str(path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS bars (symbol TEXT, as_of TEXT, payload TEXT, PRIMARY KEY(symbol, as_of))")
        conn.execute(f"PRAGMA user_version={CACHE_SCHEMA}")
        conn.executemany(
            "INSERT OR REPLACE INTO bars(symbol, as_of, payload) VALUES(?,?,?)",
            [(s, as_of, json.dumps(rows, ensure_ascii=False)) for s, rows in bars.items()],
        )
        conn.execute("DELETE FROM bars WHERE as_of NOT IN (SELECT as_of FROM (SELECT DISTINCT as_of FROM bars ORDER BY as_of DESC LIMIT 3))")
        conn.commit()


def main() -> int:
    ap = argparse.ArgumentParser(prog="cloud_select")
    ap.add_argument("--as-of", default=datetime.now().strftime("%Y%m%d"))
    ap.add_argument("--cache", default=str(ROOT / "reports/cloud_cache"))
    ap.add_argument("--out-dir", default=str(ROOT / "reports/cloud_real"))
    ap.add_argument("--financial-cache", default=str(ROOT / "reports/tdx_financial_cache_east"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    print("[1/3] 东财 DMSK 财务筛选", flush=True)
    periods = load_periods(Path(args.financial_cache))
    financial = screen(periods)
    candidates = financial["candidates"]
    if args.symbols:
        wanted = set(args.symbols)
        candidates = [x for x in candidates if x["symbol"] in wanted]
    if args.limit:
        candidates = candidates[: args.limit]
    print(f"财务候选 {len(candidates)}", flush=True)

    latest_period = next(iter(periods), "")
    name_map = (periods.get(latest_period).attrs.get("names", {}) if latest_period and periods.get(latest_period) is not None else {})
    print("[2/3] 外部 K 线（腾讯长历史，失败回退 Baostock）", flush=True)
    cache_dir = Path(args.cache)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = _cache_load(cache_dir, args.as_of)

    def load_one(item: Dict[str, Any]) -> tuple[str, Any, Any, str, str]:
        symbol = item["symbol"]
        try:
            ext = cached.get(symbol)
            if ext is None:
                ext = fetch_long_history(symbol, args.as_of)
            return symbol, item, ext, name_map.get(symbol[-6:], symbol), ""
        except Exception as exc:  # noqa: BLE001
            return symbol, item, None, symbol, f"{type(exc).__name__}: {exc}"

    results = []
    with ThreadPoolExecutor(max_workers=max(1, int(args.workers))) as pool:
        futures = [pool.submit(load_one, item) for item in candidates]
        for future in as_completed(futures):
            results.append(future.result())
    _cache_save(cache_dir, args.as_of, {s: ext for s, _, ext, _, _ in results if ext and len(ext) >= MIN_BARS_FOR_ANY_GROUP})
    rows: List[Dict[str, Any]] = []
    errors = []
    analyzed_last_dates: List[str] = []
    for symbol, item, ext, name, error in sorted(results, key=lambda x: x[0]):
        if error or not ext or len(ext) < MIN_BARS_FOR_ANY_GROUP:
            errors.append({"symbol": symbol, "error": error or f"bars={0 if not ext else len(ext)}"})
            continue
        last_date = str(ext[-1].get("datetime") or "")
        if last_date:
            analyzed_last_dates.append(last_date)
        close = np.asarray([x["close"] for x in ext], dtype=float)
        low = np.asarray([x["low"] for x in ext], dtype=float)
        condition = evaluate_close(close, low=low)
        groups = list(condition.get("matched_groups") or [])
        if not groups:
            continue
        price = float(ext[-1]["close"])
        prev_close = float(ext[-2]["close"]) if len(ext) > 1 and ext[-2].get("close") else None
        pct = ((price - prev_close) / prev_close * 100) if prev_close else None
        unavailable: List[str] = []
        for group, detail in (condition.get("groups") or {}).items():
            if detail.get("history_ok") is False:
                unavailable.append(GROUP_DISPLAY.get(group, (group, group))[0])
        for group, detail in (condition.get("new_groups") or {}).items():
            if detail.get("history_ok") is False:
                unavailable.append(GROUP_DISPLAY.get(group, (group, group))[0])
        rows.append({
            "symbol": symbol,
            "code": symbol[-6:],
            "name": name,
            "groups": groups,
            "group_rows": _group_rows(condition, groups),
            "status": "云端外部源",
            "restated": False,
            "ttm": display_ttm(item.get("ttm")),
            "g": [item.get("g1"), item.get("g2"), item.get("g3")],
            "single": display_single(item.get("single"), "eastmoney-dmsk"),
            "g4": item.get("g4") or [],
            "unavailable_groups": unavailable,
            "tags": ["DMSK"] + list(item.get("tags") or []) + ([f"不可判断组：{'、'.join(unavailable)}"] if unavailable else []),
            "data_source": "external_long_history",
            "bars": len(ext),
            "data_last_date": ext[-1]["datetime"],
            "price": price,
            "pct": pct,
        })
    rows.sort(key=selection_sort_key)
    actual_as_of = max(analyzed_last_dates) if analyzed_last_dates else args.as_of
    payload = {
        "count": len(rows),
        "meta": {**__import__("tas.build_info", fromlist=["output_meta"]).output_meta(mode="cloud_external", as_of=actual_as_of, data_sources=["eastmoney_dmsk", "external_long_history"], financial_period=f"{latest_period[:4]}-{latest_period[4:6]}-{latest_period[6:8]}" if len(latest_period) == 8 else None), "status": __import__("tas.build_info", fromlist=["data_status"]).data_status(errors=len(errors), empty=not rows, rows=len(rows))},
        "as_of": actual_as_of,
        "group_order": list(GROUP_ORDER),
        "group_labels": {g: {"short": v[0], "full": v[1]} for g, v in GROUP_DISPLAY.items()},
        "rows": rows,
    }
    stage_dir = out_dir.parent / f".{out_dir.name}.staging-{os.getpid()}-{time.time_ns()}"
    try:
        stage_dir.mkdir(parents=False, exist_ok=False)
        write_json_atomic(stage_dir / "current_full.json", payload)
        written_full = json.loads((stage_dir / "current_full.json").read_text(encoding="utf-8"))
        if len(written_full.get("rows") or []) != len(rows) or int(written_full.get("count") or 0) != len(rows):
            raise ValueError("云端 current_full 条数与命中数不一致")
        write_json_atomic(stage_dir / "meta.json", payload["meta"])
        write_json_atomic(stage_dir / "cloud_scan.json", {
            "meta": payload["meta"], "financial_source": "eastmoney_dmsk",
            "requested_as_of": args.as_of, "data_as_of": actual_as_of,
            "candidates": len(candidates), "hits": len(rows), "errors": errors,
        })
        print(f"[3/3] 命中 {len(rows)}；生成 HTML", flush=True)
        subprocess.run([sys.executable, str(ROOT / "scripts/build_selection_cards.py"), "--data", str(stage_dir / "current_full.json"), "--out-dir", str(stage_dir)], cwd=str(ROOT), check=True)
        html_files = list(stage_dir.glob("基础财务条件与技术条件选股_*.html"))
        if len(html_files) != 1:
            raise ValueError(f"暂存目录应恰有一个 HTML 报告，实际 {len(html_files)} 个")
        html_name = html_files[0].name
        scan_for_csv = {"hits": [{"symbol": r["symbol"], "name": r["name"], "price": r.get("price"), "pct": r.get("pct")} for r in rows]}
        write_csv_atomic(stage_dir / "cloud_scan.csv", build_csv_rows(scan_for_csv, payload), header=CSV_HEADER)
        names = ["current_full.json", "meta.json", "cloud_scan.json", "cloud_scan.csv", html_name]
        retire_names = []
        if len(actual_as_of) == 8 and actual_as_of.isdigit():
            iso = f"{actual_as_of[:4]}-{actual_as_of[4:6]}-{actual_as_of[6:8]}"
            retire_names = [
                p.name for p in out_dir.glob(f"*{iso}*.html")
                if p.is_file() and p.name != html_name
            ]
        _commit_staged(out_dir, stage_dir, html_name, retire_names=retire_names, names=names)
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
    print(
        f"完成：{out_dir} · 数据日 {_date_text(actual_as_of)}"
        f"{'' if actual_as_of == args.as_of else f'（请求截止 {_date_text(args.as_of)}）'}"
        f" · 命中 {len(rows)} · 错误 {len(errors)}"
    )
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
