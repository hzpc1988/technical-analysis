"""CI 一键检查：测试 + 完整性闸门 + 离线自检。

用法::

    python scripts/ci_check.py           # 全量（测试 + 完整性 + selftest）
    python scripts/ci_check.py --quick   # 测试 + 完整性（跳过 selftest）

退出码：0 全部通过；1 有失败项。
"""
from __future__ import annotations

import argparse
import os
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(name: str, cmd: list[str], *, timeout: int = 600) -> bool:
    print(f"\n===== {name} =====")
    print("$ " + " ".join(cmd))
    started = time.time()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env, timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        code = 124
    elapsed = time.time() - started
    ok = code == 0
    print(f"----- {name}: {'PASS' if ok else 'FAIL'}（{elapsed:.1f}s）")
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CI 检查")
    parser.add_argument("--quick", action="store_true", help="跳过离线自检")
    parser.add_argument("--json", action="store_true", help="输出机器可读摘要")
    args = parser.parse_args(argv)
    results: dict[str, bool] = {}
    results["pytest"] = _run("pytest", [sys.executable, "-m", "pytest", "tests", "-q"])
    results["file_index"] = _run("文件索引", [sys.executable, "scripts/build_file_index.py", "--check"])
    results["integrity"] = _run("完整性闸门", [sys.executable, "scripts/check_integrity.py"])
    results["docs"] = _run("文档结构", [sys.executable, "scripts/check_docs.py"])
    results["secrets"] = _run("密钥扫描", [sys.executable, "scripts/check_secrets.py"])
    if not args.quick:
        results["selftest"] = _run("离线自检", [sys.executable, "-m", "tas", "selftest"])
        results["release_verify"] = _run("发布校验", [sys.executable, "scripts/versionctl.py", "verify", "--full"])
        results["clean_clone"] = _run("干净副本", [sys.executable, "scripts/ci_clean_clone.py"], timeout=900)
    print("\n===== 汇总 =====")
    for name, ok in results.items():
        print(f"  {'[PASS]' if ok else '[FAIL]'} {name}")
    if args.json:
        print(json.dumps(results, ensure_ascii=False))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
