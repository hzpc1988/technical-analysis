#!/usr/bin/env python3
"""盘中实时技术条件扫描：本地前复权日线 + 腾讯当前报价。

用途：财务候选不变，只把最新报价接到最后一根日线后，重算三组技术条件。
边界：这是盘中暂定信号；收盘后以完整日线重算为准，不构成投资建议。
长历史：实时循环只读 reports/long_history/ 缓存；缺锚点时先跑 prefetch_long_history.py。
"""
from __future__ import annotations

import argparse
import csv
import json
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import tdxdata  # noqa: E402

from scripts.tdx_local_scan import build_events, parse_day, _stock_symbol  # noqa: E402
from tas.engine.condition import evaluate_close  # noqa: E402

CN = timezone(timedelta(hours=8))


def fetch_quotes(symbols: List[str]) -> Dict[str, Dict[str, Any]]:
    """批量取腾讯当前报价；失败分片跳过，不伪造。"""
    ctx = ssl._create_unverified_context()
    out: Dict[str, Dict[str, Any]] = {}
    for start in range(0, len(symbols), 50):
        chunk = symbols[start:start + 50]
        url = "https://qt.gtimg.cn/q=" + ",".join(chunk)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            raw = urllib.request.urlopen(req, timeout=20, context=ctx).read().decode("gbk", "replace")
        except Exception as exc:  # noqa: BLE001
            print(f"[警告] 报价分片失败 {start}: {exc}", file=sys.stderr)
            continue
        for line in raw.splitlines():
            if '="' not in line:
                continue
            payload = line.split('="', 1)[1].rstrip('";')
            parts = payload.split("~")
            if len(parts) < 35:
                continue
            code, name, price, ts, pct, low = parts[2], parts[1], parts[3], parts[30], parts[32], parts[34]
            symbol = next((s for s in chunk if s[-6:] == code), None)
            try:
                price_value = float(price)
                low_value = float(low)
            except (TypeError, ValueError):
                continue
            if not symbol or not ts or not (low_value > 0):
                continue
            quote_date = ts[:8]
            quote_time = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}T{ts[8:10]}:{ts[10:12]}:{ts[12:14]}+08:00"
            out[symbol] = {
                "price": price_value,
                "low": low_value,
                "name": name or symbol,
                "pct": None if pct in ("", "-") else float(pct),
                "quote_time": quote_time,
                "quote_date": quote_date,
            }
    return out

def load_paths(tdx_root: Path) -> Dict[str, Path]:
    paths: Dict[str, Path] = {}
    for market, pattern in (
        ("sh", "sh6*.day"), ("sh", "sh68*.day"),
        ("sz", "sz0*.day"), ("sz", "sz3*.day"),
        ("bj", "bj*.day"),
    ):
        for path in (tdx_root / "vipdoc" / market / "lday").glob(pattern):
            symbol = _stock_symbol(path.stem)
            if symbol:
                paths[symbol] = path
    return paths


TENCENT_HISTORY_URL = "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
_BAOSTOCK_READY = False


def fetch_long_history(symbol: str, end_date: str, start_date: str = "2018-01-01") -> List[Dict[str, Any]]:
    """腾讯日线分页拉长历史；本地 256N 锚点不足时使用。"""
    ctx = ssl._create_unverified_context()
    rows: Dict[str, Dict[str, Any]] = {}
    end = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:8]}" if len(end_date) == 8 else end_date
    for _ in range(6):
        param = f"{symbol},day,{start_date},{end},800,qfq"
        url = f"{TENCENT_HISTORY_URL}?param={urllib.parse.quote(param, safe=',')}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            payload = json.loads(urllib.request.urlopen(req, timeout=20, context=ctx).read().decode("utf-8"))
            data = (payload.get("data") or {}).get(symbol) or {}
            part = data.get("qfqday") or data.get("day") or []
        except Exception:
            break
        if not part:
            break
        for item in part:
            if item and len(item) >= 5:
                rows[str(item[0])] = {
                    "datetime": str(item[0]).replace("-", ""),
                    "close": float(item[2]),
                    "low": float(item[4]),
                }
        first = str(part[0][0])
        if first <= start_date or len(part) < 800:
            break
        end = (datetime.strptime(first, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    if not rows:
        # 腾讯历史接口可能临时 501；用 baostock 前复权日线补锚点。
        try:
            import baostock as bs
            global _BAOSTOCK_READY
            if not _BAOSTOCK_READY:
                login = bs.login()
                _BAOSTOCK_READY = login.error_code == "0"
            if _BAOSTOCK_READY:
                code = f"{symbol[:2]}.{symbol[2:]}"
                query = bs.query_history_k_data_plus(
                    code, "date,code,open,high,low,close,volume",
                    start_date=start_date, end_date=end, frequency="d", adjustflag="2",
                )
                while query.next():
                    item = query.get_row_data()
                    if len(item) >= 6:
                        rows[item[0]] = {
                            "datetime": str(item[0]).replace("-", ""),
                            "close": float(item[5]),
                            "low": float(item[4]),
                        }
        except Exception:
            pass
    return [value for _, value in sorted(rows.items())]


def _needs_long_history(condition: Dict[str, Any]) -> bool:
    missing = {
        "missing_anchor", "missing_reference_segment", "missing_prev_down",
        "missing_sum_dev", "missing_low",
    }
    for detail in (condition.get("groups") or {}).values():
        if not (detail.get("shi_up") and detail.get("duan_down")):
            continue
        if str(detail.get("restriction_reason") or "") in missing:
            return True
    for detail in (condition.get("new_groups") or {}).values():
        if not (detail.get("base_hit") or detail.get("case1_hit") or detail.get("case2_hit")):
            continue
        if str(detail.get("restriction_reason") or "") in missing:
            return True
    return False


LONG_HISTORY_DIR = ROOT / "reports" / "long_history"


def load_cached_long_history(symbol: str, as_of: str) -> List[Dict[str, Any]]:
    path = LONG_HISTORY_DIR / f"{symbol}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if str(payload.get("as_of")) > as_of:
            return []
        rows = payload.get("rows") or []
        return rows if len(rows) >= 256 else []
    except Exception:
        return []


def scan_once(tdx_root: Path, symbols: List[str]) -> Dict[str, Any]:
    quotes = fetch_quotes(symbols)
    paths = load_paths(tdx_root)
    events = build_events(tdx_root / "T0002" / "hq_cache" / "gbbq")
    rows: List[Dict[str, Any]] = []
    errors: Dict[str, str] = {}
    for index, symbol in enumerate(symbols, 1):
        path = paths.get(symbol)
        quote = quotes.get(symbol)
        if not path:
            errors[symbol] = "本地无日线"
            continue
        if not quote:
            errors[symbol] = "无实时报价"
            continue
        try:
            bars = parse_day(path)
            if len(bars) < 256:
                errors[symbol] = "日线不足 300 根"
                continue
            adjusted = tdxdata.adjust_bars(
                bars, events.get(symbol[2:], []), mode="qfq",
                price_keys=("open", "high", "low", "close"), ndigits=4,
            )
            closes = [float(x["close"]) for x in adjusted]
            lows = [float(x["low"]) for x in adjusted]
            last_date = str(adjusted[-1]["datetime"])
            qdate = str(quote["quote_date"])
            if qdate > last_date:
                closes.append(float(quote["price"]))
                lows.append(float(quote["low"]))
                bars = len(closes)
                data_last_date = qdate
            elif qdate == last_date:
                closes[-1] = float(quote["price"])
                lows[-1] = float(quote["low"])
                bars = len(closes)
                data_last_date = qdate
            else:
                bars = len(closes)
                data_last_date = last_date
            condition = evaluate_close(np.asarray(closes, dtype=float), low=np.asarray(lows, dtype=float))
            # 本地历史不足以确认锚点时，只读预取缓存；实时循环不联网拉长历史。
            if _needs_long_history(condition):
                long_rows = load_cached_long_history(symbol, qdate)
                if len(long_rows) > len(closes):
                    closes = [x["close"] for x in long_rows]
                    lows = [x["low"] for x in long_rows]
                    last_date = str(long_rows[-1]["datetime"])
                    if qdate > last_date:
                        closes.append(float(quote["price"]))
                        lows.append(float(quote["low"]))
                        data_last_date = qdate
                    elif qdate == last_date:
                        closes[-1] = float(quote["price"])
                        lows[-1] = float(quote["low"])
                        data_last_date = qdate
                    else:
                        data_last_date = last_date
                    bars = len(closes)
                    condition = evaluate_close(np.asarray(closes, dtype=float), low=np.asarray(lows, dtype=float))
            rows.append({
                "symbol": symbol,
                "name": quote.get("name") or symbol,
                "bars": bars,
                "data_last_date": data_last_date,
                "quote_time": quote["quote_time"],
                "price": quote["price"],
                "pct": quote.get("pct"),
                "condition": condition,
            })
        except Exception as exc:  # noqa: BLE001
            errors[symbol] = f"{type(exc).__name__}: {exc}"
        if index % 100 == 0:
            print(f"[{index}/{len(symbols)}] {len(rows)} 成功", flush=True)
    hits = [row for row in rows if row["condition"]["any"]]
    data_insufficient = []
    for row in rows:
        for group, detail in (row["condition"].get("groups") or {}).items():
            if not group.startswith("第"):
                continue
            reason = str(detail.get("restriction_reason") or "")
            if (
                not detail.get("hit")
                and detail.get("shi_up")
                and detail.get("duan_down")
                and detail.get("dbL_hit")
                and detail.get("extra_hit")
                and reason.startswith("missing")
            ):
                data_insufficient.append({
                    "symbol": row["symbol"], "name": row["name"],
                    "group": group, "reason": reason,
                })

        for group, detail in (row["condition"].get("new_groups") or {}).items():
            reason = str(detail.get("restriction_reason") or "")
            if (
                not detail.get("hit")
                and detail.get("base_hit")
                and (detail.get("case1_hit") or detail.get("case2_hit"))
                and reason.startswith("missing")
            ):
                data_insufficient.append({
                    "symbol": row["symbol"], "name": row["name"],
                    "group": group, "reason": reason,
                })

    as_of = max((str(r["data_last_date"]) for r in rows), default="")
    return {
        "generated_at": datetime.now(CN).isoformat(timespec="seconds"),
        "as_of": as_of,
        "mode": "realtime",
        "source": "local qfq daily + Tencent quote",
        "requested": len(symbols),
        "quoted": len(quotes),
        "analyzed": len(rows),
        "hit_count": len(hits),
        "data_insufficient_count": len(data_insufficient),
        "data_insufficient": data_insufficient,
        "hits": hits,
        "errors": errors,
    }


def write_outputs(result: Dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "realtime_scan.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out_dir / "realtime_scan.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["代码", "名称", "命中组", "报价时间", "最新价", "数据截止", "K线数"])
        for row in result["hits"]:
            writer.writerow([
                row["symbol"], row["name"], "、".join(row["condition"]["matched_groups"]),
                row["quote_time"], row["price"], row["data_last_date"], row["bars"],
            ])
    lines = [
        "# 盘中实时选股",
        "",
        f"- 生成：{result['generated_at']}",
        f"- 请求：{result['requested']} · 有报价：{result['quoted']} · 分析：{result['analyzed']} · 命中：**{result['hit_count']}**",
        "",
        "| 代码 | 名称 | 命中组 | 报价时间 | 最新价 | 数据截止 |",
        "|---|---|---|---|---:|---|",
    ]
    for row in result["hits"]:
        lines.append(
            f"| {row['symbol']} | {row['name']} | {'、'.join(row['condition']['matched_groups'])} | "
            f"{row['quote_time']} | {row['price']:.2f} | {row['data_last_date']} |"
        )
    if result.get("data_insufficient"):
        lines += ["", "### 数据不足（未通过）", ""]
        for item in result["data_insufficient"]:
            lines.append(f"- {item['symbol']} {item['name']} · {item['group']} · {item['reason']}")
    lines += ["", "口径：本地前复权日线 + 腾讯当前报价，盘中为暂定信号；收盘后以完整日线重算为准。"]
    (out_dir / "realtime_scan.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # 同步生成 HTML 卡片：复用现有 record/card 生成器，避免两套口径。
    try:
        root = Path(__file__).resolve().parents[1]
        current = out_dir / "current_full.json"
        subprocess.run([
            sys.executable, str(root / "scripts" / "build_current_records.py"),
            "--scan", str(out_dir / "realtime_scan.json"),
            "--financial", str(root / "reports" / "fin_screen_all" / "financial_candidates.json"),
            "--names", str(root / "reports" / "scan_all_a_tdx_financial_v4" / "scan_condition.json"),
            "--cells", str(root / "reports" / "cninfo_parser_v2" / "cells.json"),
            "--out", str(current),
        ], check=True, cwd=str(root))
        subprocess.run([
            sys.executable, str(root / "scripts" / "build_selection_cards.py"),
            "--data", str(current),
            "--out-dir", str(out_dir),
        ], check=True, cwd=str(root))
    except Exception as exc:  # noqa: BLE001
        print(f"[警告] HTML 生成失败：{type(exc).__name__}: {exc}", file=sys.stderr)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="realtime_scan")
    parser.add_argument("--tdx-root", default=r"D:\app\new_tdx64")
    parser.add_argument("--symbols-file", default="reports/fin_screen_all/candidates.txt")
    parser.add_argument("--out-dir", default="reports/realtime")
    parser.add_argument("--interval", type=int, default=0, help="循环间隔秒；0 只跑一次")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    symbols_path = Path(args.symbols_file)
    if not symbols_path.is_absolute():
        symbols_path = root / symbols_path
    symbols = [
        line.strip() for line in symbols_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    tdx_root = Path(args.tdx_root)
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = root / out_dir
    while True:
        result = scan_once(tdx_root, symbols)
        write_outputs(result, out_dir)
        print(f"请求 {result['requested']} · 报价 {result['quoted']} · 命中 {result['hit_count']} · {result['generated_at']}")
        if args.interval <= 0:
            return 0
        time.sleep(max(5, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
