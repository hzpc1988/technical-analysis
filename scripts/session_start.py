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
    """仅在新环境首次运行自动重建基线；同一环境后续只读跳过，不覆盖已有文件。"""
    try:
        from scripts.bootstrap_baseline import initialize_environment_baseline
        result = initialize_environment_baseline(ROOT, quiet=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] 本地基线校验/恢复失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if result.get("skipped"):
        print("当前环境已初始化过基线，自动重建跳过（需要手工恢复请运行 bootstrap_baseline.py restore）")
    elif result.get("restored"):
        print(f"新环境首次运行：已从云端封存基线重建 {result['restored']} 个本地文件")
    elif result.get("mismatched"):
        print(f"新环境首次运行：已有 {result['mismatched']} 个基线文件与封存不同，保留不覆盖")
    else:
        print("新环境首次运行：本地基线已完整，校验通过")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="session_start")
    ap.add_argument("--auto", action="store_true", help="远端可安全 fast-forward 时自动应用；默认只检查")
    args = ap.parse_args()
    print("== 本地基线 ==")
    baseline = ensure_local_baseline()
    if baseline != 0:
        return baseline
    try:
        from scripts.setup_reminder import maybe_remind
        maybe_remind(ROOT)
    except Exception as exc:  # noqa: BLE001 - 提醒是旁路，不阻断主流程
        print(f"[提醒警告] {type(exc).__name__}: {exc}", file=sys.stderr)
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
