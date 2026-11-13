"""发布完整性闸门：版本载体一致 + manifest 哈希 + 规格可加载。

用法::

    python scripts/check_integrity.py          # 全量检查
    python scripts/check_integrity.py --json   # 机器可读结果

退出码：0 通过；1 不通过（逐条打印中文原因）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_manifest import read_version, sha256_file  # noqa: E402


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def check_version_carriers(problems: list[str]) -> None:
    version = read_version()
    version_py = _read(ROOT / "tas" / "version.py")
    m = re.search(r'SKILL_VERSION\s*=\s*"([^"]+)"', version_py)
    if not m:
        problems.append("tas/version.py 里找不到 SKILL_VERSION")
    elif m.group(1) != version:
        problems.append(f"VERSION({version}) != tas/version.py SKILL_VERSION({m.group(1)})")

    pyproject = _read(ROOT / "pyproject.toml")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
    if not m:
        problems.append("pyproject.toml 里找不到 version")
    elif m.group(1) != version:
        problems.append(f"VERSION({version}) != pyproject.toml version({m.group(1)})")

    skill = _read(ROOT / "SKILL.md")
    m = re.search(r'^version:\s*([0-9][0-9.]*)\s*$', skill, re.MULTILINE)
    if not m:
        problems.append("SKILL.md frontmatter 里找不到 version")
    elif m.group(1) != version:
        problems.append(f"VERSION({version}) != SKILL.md version({m.group(1)})")


def check_manifest(problems: list[str]) -> None:
    target = ROOT / "manifest.json"
    if not target.exists():
        problems.append("manifest.json 不存在：先运行 python scripts/build_manifest.py")
        return
    manifest = json.loads(_read(target))
    if str(manifest.get("skill_version")) != read_version():
        problems.append(f"manifest skill_version({manifest.get('skill_version')}) != VERSION({read_version()})")
    for rel, entry in (manifest.get("files") or {}).items():
        path = ROOT / rel
        if not path.exists():
            problems.append(f"清单文件缺失：{rel}")
            continue
        if sha256_file(path) != entry.get("sha256"):
            problems.append(f"哈希不一致：{rel}（文档/代码改过但未重新生成 manifest）")


def check_specs(problems: list[str]) -> None:
    try:
        spec_text = _read(ROOT / "tas" / "version.py")
        m = re.search(r"SPEC_API_VERSION\s*=\s*(\d+)", spec_text)
        spec_api = int(m.group(1)) if m else 1
    except FileNotFoundError:
        problems.append("tas/version.py 缺失")
        return
    for path in sorted((ROOT / "spec").rglob("*.json")):
        rel = path.relative_to(ROOT).as_posix()
        # spec/universe/*.json 是“数据”（股票池），不是“规格”，不要求 spec_id/spec_version
        if rel.startswith("spec/universe/"):
            try:
                data = json.loads(_read(path))
            except Exception as exc:  # noqa: BLE001
                problems.append(f"股票池 JSON 解析失败：{rel}：{exc}")
                continue
            if not isinstance(data, dict) or not data.get("instruments"):
                problems.append(f"股票池缺 instruments：{rel}")
            continue
        try:
            data = json.loads(_read(path))
        except Exception as exc:  # noqa: BLE001 - 规格坏就是闸门失败
            problems.append(f"规格 JSON 解析失败：{rel}：{exc}")
            continue
        if not isinstance(data, dict):
            problems.append(f"规格不是对象：{rel}")
            continue
        if not data.get("spec_id"):
            problems.append(f"规格缺 spec_id：{rel}")
        version = data.get("spec_version")
        if not isinstance(version, int) or version < 1:
            problems.append(f"规格 spec_version 非法：{rel}")
        elif version > spec_api:
            problems.append(f"规格版本 {version} > SPEC_API_VERSION {spec_api}：{rel}")


def check_required_docs(problems: list[str]) -> None:
    required = [
        "SKILL.md",
        "AGENTS.md",
        "README.md",
        "CHANGELOG.md",
        "架构论证方案.md",
        "论证过程记录.md",
        "定义/分型笔段势-均线组-方向-力度.md",
        "定义/力度与选股口径-v1.md",
        "spec/selection/technical_baseline.json",
        "spec/strength/default.json",
        "spec/technical/default.json",
    ]
    for rel in required:
        if not (ROOT / rel).exists():
            problems.append(f"必需文件缺失：{rel}")


def run_checks() -> list[str]:
    problems: list[str] = []
    check_required_docs(problems)
    check_version_carriers(problems)
    check_specs(problems)
    check_manifest(problems)
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发布完整性闸门")
    parser.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = parser.parse_args(argv)
    problems = run_checks()
    if args.json:
        print(json.dumps({"ok": not problems, "problems": problems}, ensure_ascii=False, indent=2))
    elif problems:
        print(f"[FAIL] 完整性闸门未通过（{len(problems)} 项）：")
        for item in problems:
            print(f"  - {item}")
    else:
        print(f"[OK] 完整性闸门通过：版本载体一致、manifest 哈希一致、规格可加载（技能 v{read_version()}）")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
