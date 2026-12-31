#!/usr/bin/env python3
"""长历史预取：把 256N 锚点不足的股票补到缓存，实时选股只读缓存。

原则：实时循环不允许联网拉长历史；补历史是独立、可超时、可重试的任务。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

if __name__ == "__main__":
    _repo_root = Path(__file__).resolve().parents[1]
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(_repo_root)

from scripts._atomic import write_json_atomic, write_text_atomic  # noqa: E402
from tas.engine.condition import MIN_BARS_FOR_SELECTION  # noqa: E402
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "reports" / "long_history"


def _worker(symbol: str, end: str, target: Path) -> int:
    from tas.data.long_history import fetch_long_history

    rows = fetch_long_history(symbol, end)
    if len(rows) < MIN_BARS_FOR_SELECTION:
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(target, {"symbol": symbol, "as_of": end, "rows": rows})
    return 0


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="prefetch_long_history")
    ap.add_argument("--symbols-file", default=str(ROOT / "reports/fin_screen_all/candidates.txt"))
    ap.add_argument("--from-scan", action="store_true")
    ap.add_argument("--scan", default=str(ROOT / "reports/realtime/realtime_scan.json"))
    ap.add_argument("--all-candidates", action="store_true")
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--out-dir", default=str(OUT))
    ap.add_argument("--timeout", type=int, default=45)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)

    if args.symbols:
        symbols = list(dict.fromkeys(args.symbols))
    elif not args.all_candidates and Path(args.scan).exists():
        scan = json.loads(Path(args.scan).read_text(encoding="utf-8"))
        symbols = list(dict.fromkeys(item["symbol"] for item in scan.get("data_insufficient", []) if item.get("symbol")))
        if not symbols:
            print("扫描结果没有 data_insufficient，无需补历史。")
            return 0
    else:
        symbols = [
            line.strip() for line in Path(args.symbols_file).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    if not args.end:
        if Path(args.scan).exists():
            args.end = str(json.loads(Path(args.scan).read_text(encoding="utf-8")).get("as_of") or "")
        if not args.end:
            from datetime import datetime
            args.end = datetime.now().strftime("%Y%m%d")
    if args.limit > 0:
        symbols = symbols[: args.limit]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ok, failed = [], []
    for symbol in symbols:
        target = out_dir / f"{symbol}.json"
        if target.exists():
            try:
                cached = json.loads(target.read_text(encoding="utf-8"))
                if str(cached.get("as_of")) == args.end and len(cached.get("rows") or []) >= MIN_BARS_FOR_SELECTION:
                    ok.append(symbol)
                    continue
            except Exception:
                pass
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from scripts.prefetch_long_history import _worker; "
            "sys.exit(_worker(sys.argv[2], sys.argv[3], __import__('pathlib').Path(sys.argv[4])))"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        try:
            result = subprocess.run(
                [sys.executable, "-c", code, str(ROOT), symbol, args.end, str(target)],
                timeout=args.timeout, cwd=str(ROOT), env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            if result.returncode == 0 and target.exists():
                ok.append(symbol)
                print(f"[OK] {symbol}", flush=True)
            else:
                failed.append({"symbol": symbol, "reason": (result.stderr or "").strip()[-200:] or "fetch_failed"})
                print(f"[FAIL] {symbol}", flush=True)
        except subprocess.TimeoutExpired:
            failed.append({"symbol": symbol, "reason": "timeout"})
            print(f"[TIMEOUT] {symbol}", flush=True)
    write_json_atomic(out_dir / "manifest.json", {"as_of": args.end, "ok": ok, "failed": failed})
    print(f"完成：成功 {len(ok)}，失败 {len(failed)}；目录 {out_dir}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
