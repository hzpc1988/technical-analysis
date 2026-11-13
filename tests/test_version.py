"""版本一致性：四处载体 + 契约版本 + 规格版本上限。

发布完整性闸门（scripts/check_integrity.py）跑的是同一套规则；
这里用 pytest 再兜一遍，保证“改版本忘了同步”在测试阶段就被拦下。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from tas.version import CONTRACT_VERSION, SKILL_VERSION, SPEC_API_VERSION


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestVersionCarriers:
    def test_version_file_matches_code(self, repo_root: Path):
        assert _read(repo_root / "VERSION").strip() == SKILL_VERSION

    def test_pyproject_matches(self, repo_root: Path):
        text = _read(repo_root / "pyproject.toml")
        match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
        assert match and match.group(1) == SKILL_VERSION

    def test_skill_md_frontmatter_matches(self, repo_root: Path):
        text = _read(repo_root / "SKILL.md")
        match = re.search(r"^version:\s*([0-9][0-9.]*)\s*$", text, re.MULTILINE)
        assert match and match.group(1) == SKILL_VERSION

    def test_skill_name_stable(self, repo_root: Path):
        text = _read(repo_root / "SKILL.md")
        match = re.search(r"^name:\s*([a-z0-9-]+)\s*$", text, re.MULTILINE)
        assert match and match.group(1) == "technical-analysis-stock-selection"

    def test_contract_and_spec_api_are_int_positive(self):
        assert isinstance(CONTRACT_VERSION, int) and CONTRACT_VERSION >= 1
        assert isinstance(SPEC_API_VERSION, int) and SPEC_API_VERSION >= 1


class TestSpecs:
    def test_all_specs_load_and_have_identity(self, repo_root: Path):
        paths = sorted((repo_root / "spec").rglob("*.json"))
        assert paths, "spec 目录为空"
        for path in paths:
            data = json.loads(_read(path))
            if "spec_id" not in data:
                # universe 文件不是“规格”，跳过
                continue
            assert isinstance(data.get("spec_version"), int), path
            assert data["spec_version"] <= SPEC_API_VERSION, path
            assert data.get("status") in ("draft", "active", "deprecated"), path

    def test_selection_spec_keeps_planned_dimensions_disabled(self, repo_root: Path):
        data = json.loads(_read(repo_root / "spec" / "selection" / "technical_baseline.json"))
        dims = data["dimensions"]
        assert dims["technical"]["enabled"] is True
        for planned in ("fundamental", "fund", "capital"):
            assert dims[planned]["enabled"] is False, "planned 维度默认必须关闭，防止误以为有结果"

    def test_universe_spec(self, repo_root: Path):
        data = json.loads(_read(repo_root / "spec" / "universe" / "sample_cn.json"))
        assert len(data["instruments"]) >= 10
        for item in data["instruments"]:
            assert item["symbol"] and item["market"] in ("cn", "hk", "us")
