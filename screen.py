"""选股入口：``python screen.py [--spec ...] [--out ...]``。

等价于 ``python -m tas screen``。文件名用 ``screen.py`` 而不是 ``select.py``：
后者会遮蔽 Python 标准库 ``select`` 模块（socket/selectors 依赖它），
在仓库根目录运行 pytest / 脚本时会直接崩。
"""
from __future__ import annotations

import sys

from tas.cli import main

if __name__ == "__main__":
    sys.exit(main(["screen", *sys.argv[1:]]))
