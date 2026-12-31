#!/usr/bin/env python3
"""盘中实时技术条件扫描：本地前复权日线 + 腾讯当前报价。

用途：财务候选不变，只把最新报价接到最后一根日线后，重算三组技术条件。
边界：这是盘中暂定信号；收盘后以完整日线重算为准，不构成投资建议。
长历史：实时循环只读 reports/long_history/ 缓存；缺锚点时先跑 prefetch_long_history.py。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

if __name__ == "__main__":
    _repo_root = Path(__file__).resolve().parents[1]
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(_repo_root)

from scripts._atomic import write_csv_atomic, write_json_atomic  # noqa: E402
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import tdxdata  # noqa: E402

from scripts.tdx_local_scan import build_events, parse_day, _stock_symbol  # noqa: E402
from tas.engine.condition import MIN_BARS_FOR_ANY_GROUP, evaluate_close  # noqa: E402
from scripts.selection_report import CSV_HEADER, build_csv_rows  # noqa: E402

CN = timezone(timedelta(hours=8))


def _financial_period() -> Optional[str]:
    try:
        from scripts.tdx_financial_condition import PERIODS

        latest = str(PERIODS[0])
        if len(latest) == 8 and latest.isdigit():
            return f"{latest[:4]}-{latest[4:6]}-{latest[6:8]}"
    except Exception:  # noqa: BLE001
        pass
    return None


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


from tas.data.long_history import fetch_long_history  # noqa: E402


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


def _merge_quote_bar(
    closes: List[float],
    lows: List[float],
    last_date: str,
    quote: Dict[str, Any],
    quote_date: str,
) -> str:
    """把最新报价接到最后一根日线后；只追加或替换最后一个点，不补中间日。"""
    if quote_date > last_date:
        closes.append(float(quote["price"]))
        lows.append(float(quote["low"]))
        return quote_date
    if quote_date == last_date:
        closes[-1] = float(quote["price"])
        lows[-1] = float(quote["low"])
        return quote_date
    return last_date


LONG_HISTORY_DIR = ROOT / "reports" / "long_history"


def load_cached_long_history(symbol: str, as_of: str) -> List[Dict[str, Any]]:
    path = LONG_HISTORY_DIR / f"{symbol}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if str(payload.get("as_of")) > as_of:
            return []
        rows = payload.get("rows") or []
        return rows if len(rows) >= MIN_BARS_FOR_ANY_GROUP else []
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
            if not bars:
                errors[symbol] = f"日线不足 {MIN_BARS_FOR_ANY_GROUP} 根"
                continue
            adjusted = tdxdata.adjust_bars(
                bars, events.get(symbol[2:], []), mode="qfq",
                price_keys=("open", "high", "low", "close"), ndigits=4,
            )
            closes = [float(x["close"]) for x in adjusted]
            lows = [float(x["low"]) for x in adjusted]
            last_date = str(adjusted[-1]["datetime"])
            qdate = str(quote["quote_date"])
            data_last_date = _merge_quote_bar(closes, lows, last_date, quote, qdate)
            bars = len(closes)
            if len(closes) < MIN_BARS_FOR_ANY_GROUP:
                long_rows = load_cached_long_history(symbol, qdate)
                if len(long_rows) > len(closes):
                    closes = [float(x["close"]) for x in long_rows]
                    lows = [float(x["low"]) for x in long_rows]
                    last_date = str(long_rows[-1]["datetime"])
                    data_last_date = _merge_quote_bar(closes, lows, last_date, quote, qdate)
                    bars = len(closes)
            if len(closes) < MIN_BARS_FOR_ANY_GROUP:
                errors[symbol] = f"日线不足 {MIN_BARS_FOR_ANY_GROUP} 根"
                continue
            condition = evaluate_close(np.asarray(closes, dtype=float), low=np.asarray(lows, dtype=float))
            # 本地历史不足以确认锚点时，只读预取缓存；实时循环不联网拉长历史。
            if _needs_long_history(condition):
                long_rows = load_cached_long_history(symbol, qdate)
                if len(long_rows) > len(closes):
                    closes = [x["close"] for x in long_rows]
                    lows = [x["low"] for x in long_rows]
                    last_date = str(long_rows[-1]["datetime"])
                    data_last_date = _merge_quote_bar(closes, lows, last_date, quote, qdate)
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
            if detail.get("history_ok") is False:
                data_insufficient.append({
                    "symbol": row["symbol"], "name": row["name"],
                    "group": group, "reason": "insufficient_history",
                    "min_bars": detail.get("min_bars"),
                })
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
            if detail.get("history_ok") is False:
                data_insufficient.append({
                    "symbol": row["symbol"], "name": row["name"],
                    "group": group, "reason": "insufficient_history",
                    "min_bars": detail.get("min_bars"),
                })
                continue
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
        "meta": {**__import__("tas.build_info", fromlist=["output_meta"]).output_meta(mode="local_realtime", as_of=as_of, data_sources=["tdx", "tencent"], financial_period=_financial_period()), "status": __import__("tas.build_info", fromlist=["data_status"]).data_status(errors=len(errors), empty=not hits, rows=len(hits))},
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


def _build_staged_report(root: Path, stage_dir: Path, result: Dict[str, Any]) -> str:
    """在暂存目录生成完整报告，返回 HTML 文件名；任何错误都不触碰正式输出。"""
    write_json_atomic(stage_dir / "realtime_scan.json", result)
    write_json_atomic(stage_dir / "meta.json", result["meta"])
    current = stage_dir / "current_full.json"
    subprocess.run([
        sys.executable, str(root / "scripts" / "build_current_records.py"),
        "--scan", str(stage_dir / "realtime_scan.json"),
        "--financial", str(root / "reports" / "fin_screen_all" / "financial_candidates.json"),
        "--names", str(root / "reports" / "scan_all_a_tdx_financial_v4" / "scan_condition.json"),
        "--cells", str(root / "reports" / "cninfo_parser_v2" / "cells.json"),
        "--validation", str(root / "reports" / "fin_validation_expanded" / "expanded_validation.json"),
        "--out", str(current),
    ], check=True, cwd=str(root))
    subprocess.run([
        sys.executable, str(root / "scripts" / "build_selection_cards.py"),
        "--data", str(current),
        "--out-dir", str(stage_dir),
    ], check=True, cwd=str(root))
    full = json.loads(current.read_text(encoding="utf-8"))
    if len(full.get("rows") or []) != int(result.get("hit_count") or 0):
        raise ValueError("HTML 展示数据条数与扫描命中数不一致，拒绝生成不同口径的摘要")
    write_csv_atomic(stage_dir / "realtime_scan.csv", build_csv_rows(result, full), header=CSV_HEADER)
    html_files = list(stage_dir.glob("基础财务条件与技术条件选股_*.html"))
    if len(html_files) != 1:
        raise ValueError(f"暂存目录应恰有一个 HTML 报告，实际 {len(html_files)} 个")
    return html_files[0].name


def _commit_staged(
    out_dir: Path,
    stage_dir: Path,
    html_name: str,
    *,
    retire_names: Sequence[str] = (),
    names: Optional[Sequence[str]] = None,
) -> None:
    """全套文件校验完成后替换正式输出；替换失败则回滚到旧结果。"""
    names = list(names) if names is not None else [
        "realtime_scan.json", "meta.json", "current_full.json", "realtime_scan.csv", html_name,
    ]
    obsolete = sorted(set(retire_names) - set(names))
    backup_dir = out_dir.parent / f".{out_dir.name}.backup-{os.getpid()}-{time.time_ns()}"
    backup_dir.mkdir(parents=False, exist_ok=False)
    moved_old: List[str] = []
    moved_new: List[str] = []
    retain_backup = False
    try:
        for name in names + obsolete:
            target = out_dir / name
            if target.exists():
                os.replace(target, backup_dir / name)
                moved_old.append(name)
        for name in names:
            os.replace(stage_dir / name, out_dir / name)
            moved_new.append(name)
    except BaseException:
        rollback_errors: List[str] = []
        for name in moved_new:
            target = out_dir / name
            if target.exists():
                try:
                    target.unlink()
                except OSError as exc:
                    rollback_errors.append(f"删除新文件 {name}: {type(exc).__name__}: {exc}")
        for name in moved_old:
            backup = backup_dir / name
            if backup.exists():
                try:
                    os.replace(backup, out_dir / name)
                except OSError as exc:
                    rollback_errors.append(f"恢复旧文件 {name}: {type(exc).__name__}: {exc}")
        if rollback_errors:
            retain_backup = True
            print(
                f"[错误] 回滚未完全成功，备份保留在 {backup_dir}：{'；'.join(rollback_errors)}",
                file=sys.stderr,
            )
        raise
    finally:
        if not retain_backup:
            shutil.rmtree(backup_dir, ignore_errors=True)


def write_outputs(result: Dict[str, Any], out_dir: Path) -> bool:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[1]
    stage_dir = out_dir.parent / f".{out_dir.name}.staging-{os.getpid()}-{time.time_ns()}"
    try:
        stage_dir.mkdir(parents=False, exist_ok=False)
        html_name = _build_staged_report(root, stage_dir, result)
        as_of = str(result.get("as_of") or "")
        retire_names: List[str] = []
        if len(as_of) == 8 and as_of.isdigit():
            iso = f"{as_of[:4]}-{as_of[4:6]}-{as_of[6:8]}"
            retire_names.extend(
                path.name
                for path in out_dir.glob(f"*{iso}*.html")
                if path.is_file() and path.name != html_name
            )
        _commit_staged(out_dir, stage_dir, html_name, retire_names=retire_names)
    except Exception as exc:  # noqa: BLE001
        print(f"[错误] 选股报告生成失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return False
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
    legacy_md = out_dir / "realtime_scan.md"
    if legacy_md.exists():
        try:
            legacy_md.unlink()
        except OSError as exc:
            print(
                f"[警告] 新报告已上线，但旧 realtime_scan.md 暂未删除（{type(exc).__name__}: {exc}）；"
                "解锁后再次清理即可，不影响本次结果",
                file=sys.stderr,
            )
    return True


def check_local_data_freshness(tdx_root: Path, today: Optional[str] = None) -> tuple[Optional[bool], str]:
    """检查本地市场日线是否够新。

    最新报价日是今天：允许本地日线停在上一交易日，最后一个点由报价补上；
    最新报价日早于今天（盘前/周末/节假日）：本地日线必须至少到最新报价日。
    只检查上证指数，不逐只检查个股或中间缺口。
    """
    index_path = tdx_root / "vipdoc" / "sh" / "lday" / "sh000001.day"
    if not index_path.is_file():
        return None, "缺少本地上证指数日线，无法确认行情新鲜度"
    try:
        bars = parse_day(index_path)
    except Exception as exc:  # noqa: BLE001
        return None, f"无法读取本地上证指数日线：{type(exc).__name__}: {exc}"
    if not bars:
        return None, "本地上证指数日线为空，无法确认行情新鲜度"
    local_last = str(bars[-1]["datetime"])
    try:
        quotes = fetch_quotes(["sh000001"])
    except Exception as exc:  # noqa: BLE001
        return None, f"未取得上证指数报价：{type(exc).__name__}: {exc}"
    quote = quotes.get("sh000001") if isinstance(quotes, dict) else None
    if not quote:
        return None, "未取得上证指数报价，无法确认最新交易日"
    quote_date = str(quote.get("quote_date") or "")
    if len(quote_date) != 8 or not quote_date.isdigit():
        return None, f"上证指数报价日期无法识别：{quote_date or '空'}"
    today = today or datetime.now(CN).strftime("%Y%m%d")
    if local_last > today:
        return False, f"本地日线末根 {local_last} 晚于今天 {today}，请先检查本地行情文件与系统时间"
    try:
        history = fetch_long_history("sh000001", quote_date)
    except Exception as exc:  # noqa: BLE001
        return None, f"未取得交易日历：{type(exc).__name__}: {exc}"
    dates = sorted({str(row.get("datetime") or "") for row in history if row.get("datetime")})
    if not dates:
        return None, "交易日历为空，无法确认最新交易日"
    if quote_date == today:
        if quote_date in dates:
            index = dates.index(quote_date)
            allowed_last = dates[index - 1] if index > 0 else quote_date
        else:
            # 盘中腾讯历史可能还没有当天日线；允许本地停在上一个已收盘交易日。
            allowed_last = dates[-1]
        requirement = "最新报价日在今天，允许本地日线停在上一交易日"
    else:
        # 盘前、周末、节假日：报价日就是最近已收盘交易日，不能再往前放宽。
        if quote_date in dates:
            allowed_last = quote_date
            requirement = f"最新报价日早于今天 {today}，本地日线须至少到最新报价日"
        else:
            allowed_last = dates[-1]
            requirement = (
                f"最新报价日 {quote_date} 早于今天 {today} 且不在交易日历中，"
                f"按最近交易日 {allowed_last} 要求"
            )
    if local_last < allowed_last:
        return False, (
            f"本地日线末根 {local_last}，应至少更新到 {allowed_last}"
            f"（{requirement}）；请先在通达信下载盘后数据"
        )
    if local_last not in dates:
        return None, f"本地日线末根 {local_last} 不在腾讯指数交易日历中，无法确认"
    return True, f"本地日线末根 {local_last}，最新报价日 {quote_date}（{requirement}）"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="realtime_scan")
    parser.add_argument("--tdx-root", default=os.environ.get("TAS_TDX_ROOT") or r"D:\app\new_tdx64")
    parser.add_argument("--symbols-file", default="reports/fin_screen_all/candidates.txt")
    parser.add_argument("--out-dir", default="reports/realtime")
    parser.add_argument("--interval", type=int, default=0, help="循环间隔秒；0 只跑一次")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    # 仅新终端/新环境首次运行：从仓库内封存的云端基线归档重建缺失候选与证据；
    # 同一环境已初始化后只读跳过；已有文件（尤其更新的实时结果）绝不覆盖。
    try:
        from scripts.bootstrap_baseline import initialize_environment_baseline
        result = initialize_environment_baseline(root, quiet=True)
        if result.get("restored"):
            print(f"[基线] 新环境首次运行：已从云端封存基线重建 {result['restored']} 个本地文件", flush=True)
        from scripts.setup_reminder import maybe_remind
        maybe_remind(root)
    except Exception as exc:  # noqa: BLE001
        print(f"[基线警告] {type(exc).__name__}: {exc}", file=sys.stderr)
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
        fresh, freshness_detail = check_local_data_freshness(tdx_root)
        if fresh is False:
            print(f"[错误] 本地行情过期：{freshness_detail}", file=sys.stderr)
            return 1
        if fresh is None:
            print(f"[警告] 行情新鲜度未能自动确认：{freshness_detail}", file=sys.stderr)
        else:
            print(f"[行情] {freshness_detail}", flush=True)
        result = scan_once(tdx_root, symbols)
        freshness_payload = {
            "status": "fresh" if fresh is True else "unknown",
            "detail": freshness_detail,
            "checked_at": datetime.now(CN).isoformat(timespec="seconds"),
        }
        result["local_data_freshness"] = freshness_payload
        result.setdefault("meta", {})["local_data_freshness"] = freshness_payload
        if not write_outputs(result, out_dir):
            return 1
        print(f"请求 {result['requested']} · 报价 {result['quoted']} · 命中 {result['hit_count']} · {result['generated_at']}")
        if args.interval <= 0:
            return 0
        time.sleep(max(5, args.interval))


if __name__ == "__main__":
    _code = main()
    if _code == 0:
        try:
            from scripts.cleanup import post_task_cleanup
            post_task_cleanup()
        except Exception as _exc:  # noqa: BLE001
            print(f"[清理警告] {type(_exc).__name__}: {_exc}", file=sys.stderr)
    raise SystemExit(_code)
