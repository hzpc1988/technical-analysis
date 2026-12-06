"""CI 一键检查：测试 + 完整性闸门 + 离线自检。

用法::

    python scripts/ci_check.py           # 全量（测试 + 完整性 + selftest）
    python scripts/ci_check.py --quick   # 测试 + 完整性（跳过 selftest）

退出码：0 全部通过；1 有失败项。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(name: str, cmd: list[str]) -> bool:
    print(f"\n===== {name} =====")
    print("$ " + " ".join(cmd))
    started = time.time()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env)
    elapsed = time.time() - started
    ok = proc.returncode == 0
    print(f"----- {name}: {'PASS' if ok else 'FAIL'}（{elapsed:.1f}s）")
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CI 检查")
    parser.add_argument("--quick", action="store_true", help="跳过离线自检")
    args = parser.parse_args(argv)
    results: dict[str, bool] = {}
    results["pytest"] = _run("pytest", [sys.executable, "-m", "pytest", "tests", "-q"])
    results["file_index"] = _run("文件索引", [sys.executable, "scripts/build_file_index.py", "--check"])
    results["integrity"] = _run("完整性闸门", [sys.executable, "scripts/check_integrity.py"])
    results["docs"] = _run("文档结构", [sys.executable, "scripts/check_docs.py"])
    if not args.quick:
        results["selftest"] = _run("离线自检", [sys.executable, "-m", "tas", "selftest"])
    print("\n===== 汇总 =====")
    for name, ok in results.items():
        print(f"  {'[PASS]' if ok else '[FAIL]'} {name}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
