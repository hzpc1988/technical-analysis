"""文件索引测试：索引必须覆盖仓库文件且由脚本生成、不陈旧。"""
from __future__ import annotations

from pathlib import Path

from scripts.build_file_index import INDEX_NAME, ROOT, build_index, iter_files


def test_index_exists_and_matches_generator(repo_root: Path):
    target = repo_root / INDEX_NAME
    assert target.exists(), "缺少 文件索引.md；运行 python scripts/build_file_index.py"
    assert target.read_text(encoding="utf-8") == build_index(), "文件索引.md 不是最新；重新生成"


def test_index_covers_files_with_chinese_notes(repo_root: Path):
    text = (repo_root / INDEX_NAME).read_text(encoding="utf-8")
    entries = [line for line in text.splitlines() if line.startswith("- `")]
    assert len(entries) >= 120
    for entry in entries:
        assert "（" in entry and "）" in entry, f"索引条目缺少中文说明：{entry}"
    # 至少覆盖实现与测试目录
    for needle in ("tas/engine/divergence.py", "tas/engine/ma_alignment.py", "tests/test_divergence.py"):
        assert f"`{needle}`" in text


def test_iter_files_excludes_runtime_dirs(repo_root: Path):
    rels = {path.relative_to(ROOT).as_posix() for path in iter_files()}
    assert not any(rel.startswith(("versioning/", "reports/", "changes/", ".git/")) for rel in rels)
    assert "文件索引.md" in rels
