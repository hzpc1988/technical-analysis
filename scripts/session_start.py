#!/usr/bin/env python3
"""会话开场守卫：先对远端版本，再决定是否安全 fast-forward，最后校验版本。"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


if __name__ == "__main__":
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(ROOT)


def run(script: str, *args: str) -> int:
    return subprocess.call([PY, str(ROOT / "scripts" / script), *args], cwd=str(ROOT))


def ensure_local_baseline() -> int:
    """开场补齐缺失的本地基线；不覆盖较新的实时结果，不联网。"""
    try:
        from scripts.bootstrap_baseline import ensure_baseline
        restored = ensure_baseline(ROOT)
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] 本地基线校验/恢复失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if restored:
        print(f"已从云端封存基线补齐 {restored} 个本地文件")
    else:
        print("本地基线文件齐全")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="session_start")
    ap.add_argument("--auto", action="store_true", help="远端可安全 fast-forward 时自动应用；默认只检查")
    args = ap.parse_args()
    print("== 本地基线 ==")
    baseline = ensure_local_baseline()
    if baseline != 0:
        return baseline
    print("== 远端状态 ==")
    status = run("remote_status.py")
    if status == 0:
        print("== 版本校验 ==")
        return run("versionctl.py", "verify")
    if status == 2:
        print("远端读取失败；保持本地 last-known-good。")
        return 2
    print("== 安全对齐检查 ==")
    check = run("sync_apply.py", "--check")
    if check != 0:
        print("远端不是本地后代或工作区不干净；不自动覆盖。")
        return check
    if not args.auto:
        print("检测到远端新版本；确认后运行：python scripts/session_start.py --auto")
        return 0
    print("== 自动 fast-forward ==")
    applied = run("sync_apply.py", "--apply")
    if applied != 0:
        print("自动更新失败；已回滚或保持本地版本。")
        return applied
    print("== 版本校验 ==")
    return run("versionctl.py", "verify")


if __name__ == "__main__":
    raise SystemExit(main())
