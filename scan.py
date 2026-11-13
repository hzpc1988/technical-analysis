"""扫描入口：``python scan.py 600519 000001 ...``。

等价于 ``python -m tas scan <标的...>``；只输出读数表，不做筛选结论。
"""
from __future__ import annotations

import sys

from tas.cli import main

if __name__ == "__main__":
    sys.exit(main(["scan", *sys.argv[1:]]))
