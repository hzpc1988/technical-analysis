"""`scripts/versionctl.py` 版本管理 V2 的回归测试（全部离线、确定性）。

覆盖：语义化版本工具、迭代片段 + 哈希链账本、发布列车（多轴升版/载体同步/内容寻址/
CHANGELOG 单写者/片段归档/current 指针）、校验（载体/账本/发布清单/对象）、
diff、restore、规格自动升号、契约升号、以及“篡改必被发现”。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from scripts.versionctl import (
    Versioning,
    VersioningError,
    bump_semver,
    max_bump,
    parse_semver,
    sha256_file,
)

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 临时仓库夹具
# ---------------------------------------------------------------------------
POLICY = {
    "schema": 1,
    "skill": {
        "version_file": "VERSION",
        "carriers": [
            {"path": "tas/version.py", "pattern": r'SKILL_VERSION\s*=\s*"[^"]+"', "replace": 'SKILL_VERSION = "{version}"'},
            {"path": "pyproject.toml", "pattern": r'^version\s*=\s*"[^"]+"', "replace": 'version = "{version}"', "flags": "M"},
            {"path": "SKILL.md", "pattern": r"^version:\s*[0-9][0-9.]*\s*$", "replace": "version: {version}", "flags": "M"},
        ],
    },
    "contract": {"file": "tas/version.py", "pattern": r"CONTRACT_VERSION\s*=\s*(\d+)"},
    "spec": {
        "glob": "spec/**/*.json",
        "version_field": "spec_version",
        "id_field": "spec_id",
        "api_version_file": "tas/version.py",
        "api_version_pattern": r"SPEC_API_VERSION\s*=\s*(\d+)",
    },
    "files": {
        "explicit": ["VERSION", "pyproject.toml", "SKILL.md", "CHANGELOG.md", "版本管理方案.md", "versioning.json"],
        "dirs": ["tas", "spec"],
        "exclude_parts": ["__pycache__"],
        "exclude_suffix": [".pyc"],
        "exclude_files": ["manifest.json"],
    },
    "change_kinds": {
        "breaking": {"skill": "major", "contract": "bump", "title": "破坏性变更"},
        "contract": {"skill": "minor", "contract": "bump", "title": "契约"},
        "feat": {"skill": "minor", "title": "新功能"},
        "fix": {"skill": "patch", "title": "修复"},
        "docs": {"skill": "patch", "title": "文档"},
        "spec": {"skill": "patch", "title": "规格"},
        "test": {"skill": "none", "title": "测试"},
        "chore": {"skill": "none", "title": "杂务"},
    },
    "release": {
        "mode": "train",
        "allow_empty": False,
        "require_gates": False,
        "gates": [],
        "notes_keep_uncompressed": 20,
        "archive_changes": True,
    },
    "ledger": {"path": "versioning/ledger.jsonl", "hash_chain": True},
    "store": {
        "objects_dir": "versioning/objects",
        "releases_dir": "versioning/releases",
        "current_path": "versioning/current.json",
        "changes_dir": "changes",
        "changes_archive_dir": "changes/archive",
    },
    "git": {"mode": "off", "auto_commit": False, "auto_tag": False, "author": "Test Agent <test@local>"},
}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _minimal_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _write(root / "VERSION", "1.0.0\n")
    _write(
        root / "tas" / "version.py",
        'SKILL_VERSION = "1.0.0"\nCONTRACT_VERSION = 1\nSPEC_API_VERSION = 1\n',
    )
    _write(root / "tas" / "__init__.py", '__version__ = "1.0.0"\n')
    _write(root / "tas" / "dimensions" / "technical.py", 'dimension_id = "technical"\nversion = "1.0.0"\n')
    _write(root / "tas" / "dimensions" / "fundamental.py", 'dimension_id = "fundamental"\nversion = "0.0.0"\n')
    _write(root / "pyproject.toml", '[project]\nname = "test-skill"\nversion = "1.0.0"\n')
    _write(root / "SKILL.md", "---\nname: test-skill\nversion: 1.0.0\n---\n\n# Test Skill\n")
    _write(root / "CHANGELOG.md", "# CHANGELOG\n")
    _write(root / "版本管理方案.md", "# 版本管理方案（测试占位）\n")
    _write(root / "spec" / "selection" / "base.json", json.dumps({"spec_id": "base", "spec_version": 1, "status": "draft"}, ensure_ascii=False) + "\n")
    _write(root / "spec" / "strength" / "default.json", json.dumps({"spec_id": "strength", "spec_version": 1, "status": "draft"}, ensure_ascii=False) + "\n")
    (root / "tests").mkdir()
    _write(root / "tests" / "test_dummy.py", "def test_dummy():\n    assert True\n")
    (root / "scripts").mkdir()
    shutil.copyfile(REPO / "scripts" / "build_manifest.py", root / "scripts" / "build_manifest.py")
    shutil.copyfile(REPO / "scripts" / "_atomic.py", root / "scripts" / "_atomic.py")
    _write(root / "versioning.json", json.dumps(POLICY, ensure_ascii=False, indent=2) + "\n")
    return root


def _make_change_file(root: Path, name: str = "tas/__init__.py") -> None:
    path = root / name
    path.write_text(path.read_text(encoding="utf-8") + "\n# iteration\n", encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# 语义化版本工具
# ---------------------------------------------------------------------------
class TestSemver:
    def test_parse_and_bump(self):
        assert parse_semver("1.2.3") == (1, 2, 3)
        assert bump_semver("1.2.3", "patch") == "1.2.4"
        assert bump_semver("1.2.3", "minor") == "1.3.0"
        assert bump_semver("1.2.3", "major") == "2.0.0"
        assert bump_semver("1.2.3", "none") == "1.2.3"

    def test_invalid(self):
        with pytest.raises(ValueError):
            parse_semver("v1.2")

    def test_max_bump(self):
        assert max_bump(["none", "patch", "minor"]) == "minor"
        assert max_bump([], "none") == "none"
        assert max_bump(["major", "patch"]) == "major"


# ---------------------------------------------------------------------------
# 状态与变更片段
# ---------------------------------------------------------------------------
class TestChangeTrack:
    def test_status_initial(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        status = v.status()
        assert status["skill_version"] == "1.0.0"
        assert status["contract_version"] == 1
        assert status["train_id"] == ""
        assert status["pending_changes"] == 0
        assert status["ledger_entries"] == 0
        assert "+dev." in status["dev_version"]
        assert status["dimension_versions"]["technical"] == "1.0.0"

    def test_change_creates_fragment_and_ledger(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        result = v.change("fix", "修一个 bug", files=["tas/__init__.py"])
        assert result["ok"] and result["changed_files"] == 1
        fragment = json.loads((root / result["path"]).read_text(encoding="utf-8"))
        assert fragment["kind"] == "fix"
        assert fragment["axes"]["skill"] == "patch"
        assert fragment["files"][0]["path"] == "tas/__init__.py"
        assert len(v.load_ledger()) == 1
        # 幂等：同一变更再来一次不重复记账
        again = v.change("fix", "修一个 bug", files=["tas/__init__.py"])
        assert again["deduplicated"] is True
        assert len(v.load_ledger()) == 1

    def test_change_requires_note_and_kind(self, tmp_path):
        v = Versioning(_minimal_repo(tmp_path))
        with pytest.raises(VersioningError):
            v.change("fix", "   ", files=[])
        with pytest.raises(VersioningError):
            v.change("nonsense", "x", files=[])


# ---------------------------------------------------------------------------
# 发布列车
# ---------------------------------------------------------------------------
class TestRelease:
    def test_release_fix_bumps_patch(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "修一个 bug", files=["tas/__init__.py"])
        result = v.release(skip_gates=True)
        assert result["skill_version"] == "1.0.1"
        assert result["train_id"].startswith("20")
        assert (root / "VERSION").read_text(encoding="utf-8").strip() == "1.0.1"
        assert 'SKILL_VERSION = "1.0.1"' in (root / "tas/version.py").read_text(encoding="utf-8")
        assert 'version = "1.0.1"' in (root / "pyproject.toml").read_text(encoding="utf-8")
        assert "version: 1.0.1" in (root / "SKILL.md").read_text(encoding="utf-8")
        release_dir = root / result["release_dir"]
        assert (release_dir / "manifest.json").exists()
        assert (release_dir / "notes.md").exists()
        assert (release_dir / "checksums.txt").exists()
        current = json.loads((root / "versioning" / "current.json").read_text(encoding="utf-8"))
        assert current["train_id"] == result["train_id"]
        assert "1.0.1" in (root / "CHANGELOG.md").read_text(encoding="utf-8")
        # 片段已归档
        assert not list((root / "changes").glob("*.json"))
        assert list((root / "changes" / "archive" / result["train_id"]).glob("*.json"))
        assert v.verify()["ok"] is True

    def test_release_feat_bumps_minor_and_spec_auto_bump(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        spec = root / "spec" / "selection" / "base.json"
        data = json.loads(spec.read_text(encoding="utf-8"))
        data["description"] = "调整阈值"
        spec.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        v.change("spec", "阈值调整", files=["spec/selection/base.json"])
        result = v.release(skip_gates=True)
        assert result["skill_version"] == "1.0.1"
        manifest = json.loads((root / result["release_dir"] / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["spec_versions"]["base@2"] == 2
        assert manifest["spec_bumped"] == {"spec/selection/base.json": 2}

    def test_release_breaking_bumps_major_and_contract(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        v.change("breaking", "契约不兼容", files=["tas/__init__.py"])
        result = v.release(skip_gates=True)
        assert result["skill_version"] == "2.0.0"
        assert result["contract_version"] == 2
        assert "CONTRACT_VERSION = 2" in (root / "tas/version.py").read_text(encoding="utf-8")

    def test_release_requires_changes_unless_force(self, tmp_path):
        v = Versioning(_minimal_repo(tmp_path))
        with pytest.raises(VersioningError):
            v.release(skip_gates=True)
        forced = v.release(skip_gates=True, force=True, bump="patch")
        assert forced["skill_version"] == "1.0.1"

    def test_train_id_increments_within_day(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "第一次", files=["tas/__init__.py"])
        first = v.release(skip_gates=True)["train_id"]
        _make_change_file(root)
        v.change("fix", "第二次", files=["tas/__init__.py"])
        second = v.release(skip_gates=True)["train_id"]
        assert first != second
        assert first.rsplit("-", 1)[0] == second.rsplit("-", 1)[0]
        assert int(second.rsplit("-", 1)[1]) == int(first.rsplit("-", 1)[1]) + 1

    def test_unexpected_failure_rolls_back_whole_release(self, tmp_path, monkeypatch):
        """发布过程中任何一步异常都整体回滚（不留半发布：版本/账本/current/发布目录）。"""
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        v.change("feat", "会中途失败", files=["tas/__init__.py"])
        before_version = (root / "VERSION").read_text(encoding="utf-8")
        before_changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        before_ledger = (root / "versioning" / "ledger.jsonl").read_text(encoding="utf-8")
        original = v.append_ledger

        def boom(entry):
            if entry.get("type") == "release":
                raise RuntimeError("模拟磁盘写入失败")
            return original(entry)

        monkeypatch.setattr(v, "append_ledger", boom)
        with pytest.raises(RuntimeError):
            v.release(skip_gates=True)
        assert (root / "VERSION").read_text(encoding="utf-8") == before_version
        assert (root / "CHANGELOG.md").read_text(encoding="utf-8") == before_changelog
        assert (root / "versioning" / "ledger.jsonl").read_text(encoding="utf-8") == before_ledger
        assert not (root / "versioning" / "current.json").exists()
        if (root / "versioning" / "releases").exists():
            assert not [p for p in (root / "versioning" / "releases").iterdir() if p.is_dir() and not p.name.startswith(".")]
        # 片段保留，修好后可以重试
        assert list((root / "changes").glob("*.json"))
        # 修好后（去掉故障注入）可正常发布
        monkeypatch.undo()
        retried = Versioning(root).release(skip_gates=True)
        assert retried["skill_version"] == "1.1.0"

    def test_changelog_formatting_stable(self, tmp_path):
        """多次发布后 CHANGELOG 不能出现连续空行/段间粘连（历史踩过）。"""
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        for index in range(2):
            _make_change_file(root)
            v.change("fix", f"第 {index + 1} 次", files=["tas/__init__.py"])
            v.release(skip_gates=True)
        text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        assert text.startswith("# CHANGELOG\n\n## ")
        assert "\n\n\n" not in text
        assert text.count("\n## ") >= 2

    def test_release_dry_run_does_not_touch_files(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        v.change("feat", "新功能", files=["tas/__init__.py"])
        before = (root / "VERSION").read_text(encoding="utf-8")
        result = v.release(dry_run=True, skip_gates=True)
        assert result["dry_run"] is True
        assert result["plan"]["skill_next"] == "1.1.0"
        assert (root / "VERSION").read_text(encoding="utf-8") == before
        assert len(v.load_ledger()) == 1  # 只有变更，没有发布

    def test_gate_failure_rolls_back_carriers(self, tmp_path):
        """门禁失败必须整体回滚载体/规格/CHANGELOG，不能留下“版本号已升但发布失败”的半成品。"""
        root = _minimal_repo(tmp_path)
        policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
        policy["release"]["require_gates"] = True
        policy["release"]["gates"] = [
            {"name": "always_fail", "cmd": ["{python}", "-c", "raise SystemExit(3)"], "timeout_s": 30}
        ]
        (root / "versioning.json").write_text(json.dumps(policy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        v = Versioning(root)
        _make_change_file(root)
        v.change("feat", "会被门禁拦下", files=["tas/__init__.py"])
        before_version = (root / "VERSION").read_text(encoding="utf-8")
        before_changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        with pytest.raises(VersioningError) as exc:
            v.release()
        assert "门禁未通过" in str(exc.value)
        assert (root / "VERSION").read_text(encoding="utf-8") == before_version
        assert 'SKILL_VERSION = "1.0.0"' in (root / "tas/version.py").read_text(encoding="utf-8")
        assert (root / "CHANGELOG.md").read_text(encoding="utf-8") == before_changelog
        assert not (root / "versioning" / "current.json").exists()
        assert list((root / "changes").glob("*.json"))  # 片段未被归档，可重试
        # 修好门禁后可以正常发布
        policy["release"]["gates"] = []
        (root / "versioning.json").write_text(json.dumps(policy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        retried = Versioning(root).release(skip_gates=True)
        assert retried["skill_version"] == "1.1.0"


# ---------------------------------------------------------------------------
# 校验 / 对比 / 恢复
# ---------------------------------------------------------------------------
class TestVerify:
    def _released(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "修 bug", files=["tas/__init__.py"])
        result = v.release(skip_gates=True)
        return root, v, result

    def test_verify_ok(self, tmp_path):
        _, v, _ = self._released(tmp_path)
        assert v.verify()["ok"] is True
        assert v.verify(full=False)["problems"] == []

    def test_verify_detects_file_tamper(self, tmp_path):
        root, v, _ = self._released(tmp_path)
        (root / "tas" / "__init__.py").write_text("hacked\n", encoding="utf-8")
        result = v.verify()
        assert result["ok"] is False
        assert any("哈希不一致" in item for item in result["problems"])

    def test_verify_detects_carrier_mismatch(self, tmp_path):
        root, v, _ = self._released(tmp_path)
        (root / "VERSION").write_text("9.9.9\n", encoding="utf-8")
        result = v.verify()
        assert result["ok"] is False
        assert any("VERSION" in item or "版本载体" in item or "skill_version" in item for item in result["problems"])

    def test_verify_detects_ledger_tamper(self, tmp_path):
        root, v, _ = self._released(tmp_path)
        ledger = root / "versioning" / "ledger.jsonl"
        lines = ledger.read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[0])
        entry["payload"]["note"] = "被篡改"
        lines[0] = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = v.verify()
        assert result["ok"] is False
        assert any("hash" in item or "篡改" in item for item in result["problems"])

    def test_verify_detects_missing_object(self, tmp_path):
        root, v, result = self._released(tmp_path)
        manifest = json.loads((root / result["release_dir"] / "manifest.json").read_text(encoding="utf-8"))
        digest = manifest["files"]["VERSION"]["sha256"]
        obj = root / "versioning" / "objects" / digest[:2] / digest
        obj.unlink()
        problems = v.verify()["problems"]
        assert any("对象缺失" in item for item in problems)


class TestDiffRestore:
    def test_diff_and_restore(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "v1.0.1", files=["tas/__init__.py"])
        r1 = v.release(skip_gates=True)
        (root / "tas" / "__init__.py").write_text("new content\n", encoding="utf-8")
        v.change("fix", "v1.0.2", files=["tas/__init__.py"])
        r2 = v.release(skip_gates=True)
        diff = v.diff(r1["skill_version"], r2["skill_version"])
        assert "tas/__init__.py" in diff["modified"]
        target = tmp_path / "restore_target"
        restored = v.restore(r1["train_id"], target)
        assert restored["restored"] >= 1
        manifest = json.loads((root / r1["release_dir"] / "manifest.json").read_text(encoding="utf-8"))
        for path, info in manifest["files"].items():
            assert sha256_file(target / path) == info["sha256"]
        with pytest.raises(VersioningError):
            v.restore(r1["train_id"], root)

    def test_restore_missing_train(self, tmp_path):
        v = Versioning(_minimal_repo(tmp_path))
        with pytest.raises(VersioningError):
            v.restore("does-not-exist", tmp_path / "x")


# ---------------------------------------------------------------------------
# 载体查看 / 基线
# ---------------------------------------------------------------------------
class TestCarriersBaseline:
    def test_carriers_consistent(self, tmp_path):
        v = Versioning(_minimal_repo(tmp_path))
        data = v.carriers()
        assert data["tas/version.py"].startswith("SKILL_VERSION")
        assert v.check_carriers() == []

    def test_bom_in_carrier_is_tolerated_and_removed(self, tmp_path):
        """历史文件带 UTF-8 BOM 不应阻断发布；发布写回时统一去 BOM。"""
        root = _minimal_repo(tmp_path)
        skill = root / "SKILL.md"
        skill.write_bytes(b"\xef\xbb\xbf" + skill.read_bytes())
        v = Versioning(root)
        assert v.check_carriers() == []
        _make_change_file(root)
        v.change("fix", "bom 容忍", files=["tas/__init__.py"])
        result = v.release(skip_gates=True)
        assert result["skill_version"] == "1.0.1"
        assert not skill.read_bytes().startswith(b"\xef\xbb\xbf")
        assert "version: 1.0.1" in skill.read_text(encoding="utf-8")

    def test_init_baseline(self, tmp_path):
        root = _minimal_repo(tmp_path)
        v = Versioning(root)
        result = v.init_baseline("测试基线")
        assert result["ok"] and result["skill_version"] == "1.0.0"
        assert (root / "VERSION").read_text(encoding="utf-8").strip() == "1.0.0"  # 基线不升版本
        current = json.loads((root / "versioning" / "current.json").read_text(encoding="utf-8"))
        assert current["train_id"] == result["train_id"]
        assert v.verify()["ok"] is True
