"""直接分析：``python analyze.py 600519 [--html report.html]``。

等价于 ``python -m tas analyze <标的...>``；保留这个入口是为了让用户/AI
不必记子命令——SKILL.md 的路由规则也是这么写的。
"""
from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    _repo_root = Path(__file__).resolve().parent
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(_repo_root)

from tas.cli import main  # noqa: E402


def _post_task_cleanup() -> None:
    """任务收尾清理；失败只提示，不改变分析/选股主流程的退出码。"""
    try:
        from scripts.cleanup import post_task_cleanup
        post_task_cleanup()
    except Exception as exc:  # noqa: BLE001
        print(f"[清理警告] {type(exc).__name__}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    from tas.skill.triggers import SCREEN_TRIGGERS
    raw = sys.argv[1:]
    code = 0
    try:
        if raw and raw[0] in SCREEN_TRIGGERS:
            import subprocess
            from tas.skill.env import screen_argv
            script, *args = screen_argv(raw[1:])
            code = subprocess.call([sys.executable, script, *args])
        else:
            code = main(["analyze", *raw])
    finally:
        _post_task_cleanup()
    sys.exit(code)
