#!/usr/bin/env python3
"""背离告警 / 监控（第 5 项）：扫描股票池，报告“新出现”的底/顶背离事件。

设计：
- 状态文件 ``versioning/divergence_state.json`` 记住已见过的 ``symbol:level:bar``；
- 首次运行默认只建立基线、不发告警（避免一次把历史全刷出来）；``--send-baseline`` 可强制发；
- 输出 ``reports/divergence_alerts/<时间戳>/alerts.json`` + ``.md``，并更新 ``latest.json``；
- 可选 webhook（``TAS_DIVERGENCE_WEBHOOK`` 或 ``TAS_RELEASE_WEBHOOK``），失败不改变退出结果；
- 只做监控与描述，不构成买卖建议。

用法::

    python scripts/divergence_alert.py --synthetic            # 离线链路
    python scripts/divergence_alert.py --symbols 600519 sh000001
    python scripts/divergence_alert.py --universe spec/universe/sample_cn.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.data.feed import DataFeed  # noqa: E402
from tas.engine import divergence  # noqa: E402

STATE_PATH = ROOT / "versioning" / "divergence_state.json"
OUTPUT_DIR = ROOT / "reports" / "divergence_alerts"


def load_state(path: Path = STATE_PATH) -> Dict[str, Any]:
    if not path.exists():
        return {"schema": 1, "seen": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"schema": 1, "seen": {}}
    if not isinstance(data, dict):
        return {"schema": 1, "seen": {}}
    data.setdefault("seen", {})
    return data


def save_state(state: Dict[str, Any], path: Path = STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def event_key(event: Dict[str, Any]) -> str:
    return f"{event['symbol']}:{event['level']}:{event['bar']}"


def collect_events(symbol: str, df, *, N: float = 1.0) -> List[Dict[str, Any]]:
    """取当前帧所有 active 事件（每档每根一个事件）。"""
    result = divergence.analyze(df, N=N)
    events: List[Dict[str, Any]] = []
    dates = [str(x) for x in df.index]
    for level, item in (result.get("levels") or {}).items():
        if not isinstance(item, dict):
            continue
        for event in item.get("events") or []:
            bar = int(event.get("bar", -1))
            if bar < 0:
                continue
            events.append(
                {
                    "symbol": str(symbol),
                    "level": str(level),
                    "direction": str(item.get("direction") or ""),
                    "bar": bar,
                    "date": str(event.get("date") or (dates[bar] if bar < len(dates) else "")),
                    "child_sum_dev": event.get("child_sum_dev"),
                    "reference_extreme": event.get("reference_extreme"),
                    "bars_since_parent_extreme": event.get("bars_since_parent_extreme"),
                }
            )
    return events


def diff_events(previous: Dict[str, List[str]], current: Iterable[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, List[str]]]:
    """返回 (新事件, 更新后的 seen)。"""
    seen = {key: list(value) for key, value in previous.items()}
    new_events: List[Dict[str, Any]] = []
    for event in current:
        key = str(event["symbol"])
        event_id = f"{event['level']}@{event['bar']}"
        bucket = seen.setdefault(key, [])
        if event_id in bucket:
            continue
        bucket.append(event_id)
        # 每个标的最多保留 500 个历史 id，避免状态无限增长
        seen[key] = bucket[-500:]
        new_events.append(dict(event))
    return new_events, seen


def _post_webhook(payload: Dict[str, Any]) -> Optional[str]:
    url = (os.environ.get("TAS_DIVERGENCE_WEBHOOK") or os.environ.get("TAS_RELEASE_WEBHOOK") or "").strip()
    if not url:
        return None
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "TAS-DivergenceAlert/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - 用户配置的 webhook
            return f"HTTP {getattr(response, 'status', 0)}"
    except Exception as exc:  # noqa: BLE001 - 告警通道失败不影响结果
        return f"{type(exc).__name__}: {exc}"


def build_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        "# 背离告警",
        "",
        f"- 生成：{payload['generated_at']}",
        f"- 扫描标的：{len(payload['symbols'])}",
        f"- 新事件：{len(payload['new_events'])}",
    ]
    if payload.get("baseline"):
        lines.append("- 本次为首次基线：只记录状态，不视为新告警")
    lines += ["", "| 标的 | 档位 | 方向 | 日期 | 离差和 | 前极值 |", "|---|---|---|---:|---:|---:|"]
    for event in payload["new_events"]:
        lines.append(
            f"| {event['symbol']} | {event['level']} | {event['direction']} | {event['date']} | "
            f"{event.get('child_sum_dev')} | {event.get('reference_extreme')} |"
        )
    if not payload["new_events"]:
        lines.append("| — | — | — | — | — | — |")
    lines += ["", "> 只做事件监控与描述，不构成买卖建议；历史信号不代表未来。", ""]
    return "\n".join(lines)


def run(
    symbols: Sequence[str],
    *,
    start: str = "2018-01-01",
    offline: bool = False,
    synthetic: bool = False,
    cache_dir: Optional[str] = None,
    send_baseline: bool = False,
    notify: bool = False,
    state_path: Path = STATE_PATH,
    output_dir: Path = OUTPUT_DIR,
    N: float = 1.0,
) -> Dict[str, Any]:
    feed = DataFeed(cache_dir=cache_dir, offline=offline, synthetic=synthetic)
    all_events: List[Dict[str, Any]] = []
    failures: List[Dict[str, str]] = []
    for symbol in symbols:
        try:
            bar = feed.fetch(symbol, start=start)
            all_events.extend(collect_events(symbol, bar.frame, N=N))
        except Exception as exc:  # noqa: BLE001
            failures.append({"symbol": str(symbol), "error": f"{type(exc).__name__}: {exc}"[:300]})
    state = load_state(state_path)
    baseline = state_path.exists() is False
    new_events, seen = diff_events(state.get("seen") or {}, all_events)
    state["seen"] = seen
    save_state(state, state_path)
    effective = new_events if (not baseline or send_baseline) else []
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    out = output_dir / stamp
    out.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": 1,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "symbols": list(symbols),
        "baseline": baseline,
        "new_events": effective,
        "all_active_events": all_events,
        "failures": failures,
        "notify": None,
        "disclaimer": "只做事件监控与描述，不构成买卖建议；历史信号不代表未来。",
    }
    if notify and effective:
        payload["notify"] = _post_webhook(payload)
    (out / "alerts.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out / "alerts.md").write_text(build_markdown(payload), encoding="utf-8")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    payload["outputs"] = {"json": str((out / "alerts.json").relative_to(ROOT)), "md": str((out / "alerts.md").relative_to(ROOT))}
    return payload


def load_universe(path: str) -> List[str]:
    data = json.loads((ROOT / path).read_text(encoding="utf-8"))
    items = data.get("symbols") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("universe 文件应为 list 或 {symbols: [...]}")
    out: List[str] = []
    for item in items:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            value = item.get("symbol") or item.get("code")
            if value:
                out.append(str(value))
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="divergence_alert", description="背离告警/监控")
    parser.add_argument("--symbols", nargs="+", default=None)
    parser.add_argument("--universe", default=None, help="股票池 JSON（list 或 {symbols: [...]}）")
    parser.add_argument("--start", default="2018-01-01")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--send-baseline", action="store_true", help="首次运行也发送基线事件")
    parser.add_argument("--notify", action="store_true", help="有新事件时 POST webhook")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    symbols = args.symbols or (load_universe(args.universe) if args.universe else ["sh600519", "sh000001", "510300"])
    payload = run(
        symbols,
        start=args.start,
        offline=args.offline,
        synthetic=args.synthetic,
        cache_dir=args.cache_dir,
        send_baseline=args.send_baseline,
        notify=args.notify,
    )
    if args.json:
        print(json.dumps({key: payload[key] for key in ("generated_at", "symbols", "baseline", "new_events", "failures", "notify", "outputs")}, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"[完成] 扫描 {len(symbols)} 标的，失败 {len(payload['failures'])}，新事件 {len(payload['new_events'])}（baseline={payload['baseline']}）")
        print(f"       输出：{payload['outputs']['json']} / {payload['outputs']['md']}")
        if payload.get("notify"):
            print(f"       webhook：{payload['notify']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
