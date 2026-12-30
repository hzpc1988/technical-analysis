"""生成 ``manifest.json``：发布完整性闸门的基准。

收录范围（改这些文件就必须重新生成）：文档、规格、顶层脚本、`tas/**/*.py`、`tests/*.py`、`scripts/*.py`。

用法::

    python scripts/build_manifest.py            # 写 manifest.json
    python scripts/build_manifest.py --check    # 只校验，不写（CI 用）

清单本身不含时间戳之外的随机信息；``generated_at`` 不参与哈希校验。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts._atomic import write_json_atomic  # noqa: E402

#: 必须进清单的文件/目录（相对仓库根）
DOC_FILES = [
    "SKILL.md",
    "AGENTS.md",
    "README.md",
    "文件索引.md",
    "CHANGELOG.md",
    "财务和技术条件选股Skill方案.md",
    "论证过程记录.md",
    "交付说明.md",
    "版本管理方案.md",
    "versioning.json",
    ".ta-skill.json",
    "定义/分型笔段势-均线组-方向-力度.md",
    "定义/三个技术条件口径.md",
    "pyproject.toml",
    "analyze.py",
]
DOC_DIRS = ["spec", "docs"]
CODE_DIRS = ["tas", "tests", "scripts"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", "reports"}
SKIP_SUFFIX = {".pyc", ".pyo"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_files() -> list[Path]:
    files: list[Path] = []
    for rel in DOC_FILES:
        path = ROOT / rel
        if path.exists():
            files.append(path)
    for rel in DOC_DIRS:
        base = ROOT / rel
        if base.exists():
            files.extend(sorted(p for p in base.rglob("*") if p.is_file()))
    for rel in CODE_DIRS:
        base = ROOT / rel
        if base.exists():
            files.extend(sorted(p for p in base.rglob("*") if p.is_file()))
    out: list[Path] = []
    for path in files:
        parts = set(path.relative_to(ROOT).parts)
        if parts & SKIP_PARTS:
            continue
        if path.suffix.lower() in SKIP_SUFFIX:
            continue
        out.append(path)
    return sorted(set(out), key=lambda p: p.relative_to(ROOT).as_posix())


def read_version() -> str:
    return (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def read_contract_version() -> str:
    text = (ROOT / "tas" / "version.py").read_text(encoding="utf-8")
    match = re.search(r'CONTRACT_VERSION\s*=\s*(\d+)', text)
    return match.group(1) if match else "0"


def build() -> dict:
    files = {}
    for path in iter_files():
        rel = path.relative_to(ROOT).as_posix()
        files[rel] = {"sha256": sha256_file(path), "size": path.stat().st_size}
    return {
        "manifest_version": 1,
        "skill_version": read_version(),
        "contract_version": int(read_contract_version()),
        "file_count": len(files),
        "generated_at": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "files": files,
    }


def verify(manifest: dict) -> list[str]:
    """返回问题列表；空列表 = 通过。"""
    problems: list[str] = []
    files = manifest.get("files") or {}
    if not files:
        problems.append("manifest.json 没有任何文件条目")
    for rel, entry in files.items():
        path = ROOT / rel
        if not path.exists():
            problems.append(f"清单文件缺失：{rel}")
            continue
        if sha256_file(path) != entry.get("sha256"):
            problems.append(f"哈希不一致：{rel}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成/校验 manifest.json")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = parser.parse_args(argv)
    target = ROOT / "manifest.json"
    if args.check:
        if not target.exists():
            print("[FAIL] manifest.json 不存在，请先运行 python scripts/build_manifest.py")
            return 1
        manifest = json.loads(target.read_text(encoding="utf-8"))
        problems = verify(manifest)
        if problems:
            print(f"[FAIL] manifest 校验失败 {len(problems)} 项：")
            for item in problems[:30]:
                print(f"  - {item}")
            return 1
        print(f"[OK] manifest 校验通过：{manifest.get('file_count')} 个文件")
        return 0
    manifest = build()
    write_json_atomic(target, manifest)
    print(f"[OK] 已生成 {target}：{manifest['file_count']} 个文件，技能 v{manifest['skill_version']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
