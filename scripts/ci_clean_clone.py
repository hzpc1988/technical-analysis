#!/usr/bin/env python3
"""干净副本门禁：复制源码树（排除 reports/cache/.git）后跑 ci_check --quick。"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IGNORE = shutil.ignore_patterns(
    ".git", "reports", "cache", "_deps", "__pycache__", ".pytest_tmp", ".pytest_cache",
    "*.pyc", "*.log", "versioning/objects", "_clean_tmp",
)


def main() -> int:
    temp = ROOT / "_clean_tmp"
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True, exist_ok=True)
    dest = temp / "repo"
    try:
        shutil.copytree(ROOT, dest, ignore=IGNORE)
        env = dict(__import__("os").environ)
        env["PYTHONPATH"] = str(dest) + __import__("os").pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run([sys.executable, "scripts/ci_check.py", "--quick"], cwd=str(dest), env=env, timeout=900)
        return proc.returncode
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
