"""`scripts/publish_gitee.py` 发布一致性逻辑测试（离线；不推送、不联网）。

真实推送在交付时人工执行一次（见 `版本管理方案.md` §十二）；这里覆盖：
凭据解析、git blob 哈希口径、发布清单 vs 远端 tree 比对、发布状态落盘、
dry-run 计划、以及用假 GiteeApi 走通 `--verify-only` 的“已一致/不一致”两条路径。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from scripts import publish_gitee
from scripts.versionctl import Versioning

from test_versionctl import _make_change_file, _minimal_repo


def _repo_with_git_and_release(tmp_path: Path) -> Path:
    root = _minimal_repo(tmp_path)
    # 配置 Gitee 发布（凭据文件放在仓库外，模拟真实布局）
    cred = tmp_path / "gitee_cred.txt"
    cred.write_text("https://tester:token123@gitee.com\n", encoding="utf-8")
    policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
    policy["publish"] = {
        "gitee": {
            "remote": "https://gitee.com/example/technical-analysis.git",
            "owner": "example",
            "repo": "technical-analysis",
            "branch": "master",
            "credential_file": str(cred),
        }
    }
    (root / "versioning.json").write_text(json.dumps(policy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # 初始化本地 git 并提交（发布校验依赖 HEAD/tree）
    from dulwich import porcelain

    porcelain.init(str(root))
    paths = ["VERSION", "pyproject.toml", "SKILL.md", "CHANGELOG.md", "tas", "spec", "scripts", "versioning.json", "tests"]
    porcelain.add(str(root), paths=[p for p in paths if (root / p).exists()])
    porcelain.commit(str(root), message=b"test baseline", author=b"Test <t@local>", committer=b"Test <t@local>")
    # 发一车（测试仓库 git mode=off，不会重复 commit）
    v = Versioning(root)
    _make_change_file(root)
    v.change("feat", "测试发布", files=["tas/__init__.py"])
    v.release(skip_gates=True)
    return root


class TestCredential:
    def test_parse_url_format(self):
        assert publish_gitee.parse_credential_text("https://u1:tok@gitee.com") == ("u1", "tok")
        assert publish_gitee.parse_credential_text("https://u2:tok@gitee.com\n") == ("u2", "tok")

    def test_parse_user_colon_token(self):
        assert publish_gitee.parse_credential_text("user:secret") == ("user", "secret")

    def test_parse_invalid(self):
        with pytest.raises(publish_gitee.PublishError):
            publish_gitee.parse_credential_text("这个格式不对")

    def test_load_from_file(self, tmp_path, monkeypatch):
        monkeypatch.delenv("GITEE_TOKEN", raising=False)
        cred = tmp_path / "cred.txt"
        cred.write_text("https://u:tok@gitee.com\n", encoding="utf-8")
        user, token, source = publish_gitee.load_credentials({"credential_file": str(cred)}, tmp_path)
        assert (user, token) == ("u", "tok")
        assert source.startswith("file:")

    def test_load_from_env_priority(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GITEE_USER", "envuser")
        monkeypatch.setenv("GITEE_TOKEN", "envtoken")
        cred = tmp_path / "cred.txt"
        cred.write_text("https://file:filetok@gitee.com\n", encoding="utf-8")
        user, token, source = publish_gitee.load_credentials({"credential_file": str(cred)}, tmp_path)
        assert (user, token, source) == ("envuser", "envtoken", "env")

    def test_missing_credentials_message(self, tmp_path, monkeypatch):
        monkeypatch.delenv("GITEE_TOKEN", raising=False)
        with pytest.raises(publish_gitee.PublishError) as exc:
            publish_gitee.load_credentials({}, tmp_path)
        assert "凭据" in str(exc.value)


class TestGitBlobHash:
    def test_known_vector(self, tmp_path):
        path = tmp_path / "hello.txt"
        path.write_bytes(b"hello")
        # git hash-object "hello" 的已知值
        assert publish_gitee.local_git_blob_sha1(path) == "b6fc4c620b67d95f953a5c1c1230aaab5db5a1b0"

    def test_empty_file(self, tmp_path):
        path = tmp_path / "empty"
        path.write_bytes(b"")
        expected = hashlib.sha1(b"blob 0\0").hexdigest()
        assert publish_gitee.local_git_blob_sha1(path) == expected


class TestSnapshotCompare:
    def _manifest(self, files: dict) -> dict:
        return {"files": {name: {"sha256": "x"} for name in files}}

    def test_ok(self, tmp_path):
        for name in ("a.txt", "b.txt", "extra.txt"):
            (tmp_path / name).write_text(name, encoding="utf-8")
        manifest = self._manifest({"a.txt": 1, "b.txt": 1})
        tree = {name: {"sha": publish_gitee.local_git_blob_sha1(tmp_path / name)} for name in ("a.txt", "b.txt", "extra.txt")}
        result = publish_gitee.compare_release_snapshot(manifest, tmp_path, tree)
        assert result["ok"] is True
        assert result["checked"] == 2

    def test_missing_and_mismatch(self, tmp_path):
        (tmp_path / "a.txt").write_text("a", encoding="utf-8")
        (tmp_path / "b.txt").write_text("b", encoding="utf-8")
        manifest = self._manifest({"a.txt": 1, "b.txt": 1})
        tree = {"a.txt": {"sha": "deadbeef"}}
        result = publish_gitee.compare_release_snapshot(manifest, tmp_path, tree)
        assert result["ok"] is False
        assert "a.txt" in result["mismatched"]
        assert "b.txt" in result["missing"]


class TestPublishState:
    def test_write_state_and_history(self, tmp_path):
        publish_gitee.write_publish_state(tmp_path, {"status": "verified", "train_id": "x"})
        publish_gitee.write_publish_state(tmp_path, {"status": "mismatch", "train_id": "y"})
        latest = json.loads((tmp_path / "versioning" / "publish_state.json").read_text(encoding="utf-8"))
        assert latest["train_id"] == "y"
        lines = (tmp_path / "versioning" / "publish_history.jsonl").read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 2


class TestDryRun:
    def test_dry_run_plan(self, tmp_path):
        root = _repo_with_git_and_release(tmp_path)
        code = publish_gitee.main(["--root", str(root), "--dry-run", "--json"])
        assert code == 0

    def test_missing_release_returns_2(self, tmp_path):
        root = _minimal_repo(tmp_path)
        code = publish_gitee.main(["--root", str(root), "--dry-run"])
        assert code == 2


class _FakeApi:
    def __init__(self, token, api_base, owner, repo, *, drop_file: str = ""):
        self.drop_file = drop_file

    def branch_sha(self, branch):
        return publish_gitee.local_head_info(Path(os.environ["PUBLISH_TEST_ROOT"]))["head"]

    def tags(self):
        from pathlib import Path

        ctx = Path(os.environ["PUBLISH_TEST_ROOT"])
        v = Versioning(ctx)
        info = publish_gitee.local_head_info(ctx)
        current = publish_gitee.read_json(v.current_path) or {}
        manifest = publish_gitee.read_json(v.releases_dir / current["train_id"] / "manifest.json") or {}
        tags = dict(info["tags"])
        tags[f"v{manifest.get('skill_version')}"] = info["head"]
        tags[f"train-{current['train_id']}"] = info["head"]
        return tags

    def tree(self, sha):
        from pathlib import Path

        root = Path(os.environ["PUBLISH_TEST_ROOT"])
        v = Versioning(root)
        current = publish_gitee.read_json(v.current_path) or {}
        manifest = publish_gitee.read_json(v.releases_dir / current["train_id"] / "manifest.json") or {}
        tree = {}
        for name in manifest.get("files") or {}:
            path = root / name
            if path.exists() and name != self.drop_file:
                tree[name] = {"sha": publish_gitee.local_git_blob_sha1(path)}
        return tree


class TestVerifyOnly:
    def test_verified(self, tmp_path, monkeypatch):
        root = _repo_with_git_and_release(tmp_path)
        monkeypatch.setenv("PUBLISH_TEST_ROOT", str(root))
        monkeypatch.setattr(publish_gitee, "GiteeApi", _FakeApi)
        code = publish_gitee.main(["--root", str(root), "--verify-only", "--json"])
        assert code == 0
        state = json.loads((root / "versioning" / "publish_state.json").read_text(encoding="utf-8"))
        assert state["status"] == "verified"
        assert state["snapshot"]["ok"] is True

    def test_mismatch_fails(self, tmp_path, monkeypatch):
        root = _repo_with_git_and_release(tmp_path)
        monkeypatch.setenv("PUBLISH_TEST_ROOT", str(root))
        current = publish_gitee.read_json(Versioning(root).current_path) or {}
        manifest = publish_gitee.read_json(Versioning(root).releases_dir / current["train_id"] / "manifest.json") or {}
        drop = next(iter(manifest.get("files") or {}))
        monkeypatch.setattr(
            publish_gitee,
            "GiteeApi",
            lambda token, api_base, owner, repo: _FakeApi(token, api_base, owner, repo, drop_file=drop),
        )
        code = publish_gitee.main(["--root", str(root), "--verify-only"])
        assert code == 1
        state = json.loads((root / "versioning" / "publish_state.json").read_text(encoding="utf-8"))
        assert state["status"] == "mismatch"

    def test_mismatch_fails_with_json_flag(self, tmp_path, monkeypatch):
        root = _repo_with_git_and_release(tmp_path)
        monkeypatch.setenv("PUBLISH_TEST_ROOT", str(root))
        current = publish_gitee.read_json(Versioning(root).current_path) or {}
        manifest = publish_gitee.read_json(Versioning(root).releases_dir / current["train_id"] / "manifest.json") or {}
        drop = next(iter(manifest.get("files") or {}))
        monkeypatch.setattr(
            publish_gitee,
            "GiteeApi",
            lambda token, api_base, owner, repo: _FakeApi(token, api_base, owner, repo, drop_file=drop),
        )
        code = publish_gitee.main(["--root", str(root), "--verify-only", "--json"])
        assert code == 1
