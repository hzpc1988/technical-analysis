"""直接分析：``python analyze.py 600519 [--html report.html]``。

等价于 ``python -m tas analyze <标的...>``；保留这个入口是为了让用户/AI
不必记子命令——SKILL.md 的路由规则也是这么写的。
"""
from __future__ import annotations

import sys

from tas.cli import main

if __name__ == "__main__":
    sys.exit(main(["analyze", *sys.argv[1:]]))
