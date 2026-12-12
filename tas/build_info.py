"""输出身份：从 versionctl 的 tree_fingerprint 派生 build_id，不新增存储。"""
from __future__ import annotations

import json
import platform
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]


def _current() -> Dict[str, Any]:
    try:
        return json.loads((ROOT / "versioning/current.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def build_id() -> str:
    cur = _current()
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip() if (ROOT / "VERSION").exists() else ""
    tree = str(cur.get("tree_fingerprint") or "")
    if cur.get("skill_version") == version and tree:
        return f"{cur.get('train_id', 'release')}:{tree[:12]}"
    return f"dev:{version or 'unknown'}"


def output_meta(*, mode: str, as_of: str, data_sources: list[str], financial_period: str | None = None) -> Dict[str, Any]:
    """统一 envelope 片段；status/empty 由调用者按实际结果补充。"""
    return {
        "report_schema": 1,
        "build_id": build_id(),
        "mode": mode,
        "as_of": as_of,
        "financial_period": financial_period or "unknown",
        "data_sources": list(dict.fromkeys(data_sources)),
        "tool_versions": {
            "python": sys.version.split()[0],
            "platform": platform.system(),
        },
        "status": "ok",
        "empty": False,
    }


def data_status(*, errors: int = 0, empty: bool = False, rows: int = 0) -> str:
    if errors:
        return "failed" if rows == 0 else "unknown"
    return "empty" if empty else "ok"
