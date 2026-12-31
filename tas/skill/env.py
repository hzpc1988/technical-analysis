"""运行环境探测：本地 TDX 与云端外部源的分流。"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List


def detect_environment(tdx_root: str | None = None) -> Dict[str, Any]:
    root = Path(tdx_root or os.environ.get("TAS_TDX_ROOT") or r"D:\app\new_tdx64")
    sh = (root / "vipdoc" / "sh" / "lday").is_dir()
    sz = (root / "vipdoc" / "sz" / "lday").is_dir()
    if sh and sz:
        return {"mode": "local_tdx", "reason": "tdx_vipdoc_present", "tdx_root": str(root)}
    return {"mode": "cloud_external", "reason": "tdx_vipdoc_missing", "tdx_root": str(root)}


def screen_argv(rest: List[str] | None = None) -> List[str]:
    """返回选股应执行的脚本 argv（不含 python）。"""
    rest = list(rest or [])
    env = detect_environment()
    root = Path(__file__).resolve().parents[2]
    if env["mode"] == "local_tdx":
        return [str(root / "scripts" / "realtime_scan.py"), "--tdx-root", str(env["tdx_root"]), *rest]
    return [str(root / "scripts" / "cloud_select.py"), "--out-dir", "reports/cloud_real", "--workers", "4", *rest]


__all__ = ["detect_environment", "screen_argv"]
