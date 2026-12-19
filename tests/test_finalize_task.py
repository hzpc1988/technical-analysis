"""任务收尾自动化：自动登记改动与补提交发布元数据的离线回归。"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from dulwich import porcelain
from dulwich.repo import Repo

import scripts.finalize_task as finalize_mod
from scripts.finalize_task import (
    _extract_json,
    commit_release_metadata,
    ensure_release_metadata,
    record_uncovered_changes,
    update_remote_tracking_ref,
)
from scripts.versionctl import Versioning

from test_versionctl import _minimal_repo


def _repo_with_release(tmp_path: Path) -> tuple[Path, Versioning]:
    root = _minimal_repo(tmp_path)
    v = Versioning(root)
    v.change("fix", "基线发布", files=["tas/__init__.py"])
    v.release(skip_gates=True)
    return root, v


def test_record_uncovered_changes_automatically_and_without_duplicates(tmp_path: Path):
    root, v = _repo_with_release(tmp_path)
    target = root / "tas" / "__init__.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# first edit\n", encoding="utf-8")

    first = record_uncovered_changes(v, kind="fix", scope="finalize", note="自动收尾")
    assert first["recorded"] is True
    assert first["files"] == ["tas/__init__.py"]
    assert first["id"].startswith("chg-")
    assert len(v.pending_changes()) == 1

    second = record_uncovered_changes(v, kind="fix", scope="finalize", note="自动收尾")
    assert second["recorded"] is False
    assert len(v.pending_changes()) == 1

    target.write_text(target.read_text(encoding="utf-8") + "# second edit\n", encoding="utf-8")
    third = record_uncovered_changes(v, kind="fix", scope="finalize", note="自动收尾")
    assert third["recorded"] is True
    assert third["files"] == ["tas/__init__.py"]
    assert len(v.pending_changes()) == 2


def test_extract_json_ignores_progress_prefix():
    output = '[发车] 待发布片段 1 个，开始发布……\n{"ok": true, "action": "released"}\n'
    assert _extract_json(output) == {"ok": True, "action": "released"}
    assert _extract_json("not json") is None


def test_commit_release_metadata_is_idempotent(tmp_path: Path):
    root = tmp_path / "gitrepo"
    root.mkdir()
    porcelain.init(str(root))
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    porcelain.add(str(root), paths=["base.txt"])
    porcelain.commit(
        str(root), message=b"baseline",
        author=b"Test <t@local>", committer=b"Test <t@local>",
    )
    git_json = root / "versioning" / "releases" / "T1" / "git.json"
    git_json.parent.mkdir(parents=True)
    git_json.write_text('{"commit":"abc"}\n', encoding="utf-8")

    first = commit_release_metadata(root, "T1", "Test <t@local>")
    assert first["ok"] is True and first["skipped"] is False
    assert first["commit"]
    repo = Repo(str(root))
    try:
        status = porcelain.status(repo)
        assert not status.staged["add"]
        assert not status.untracked
        assert not status.unstaged
    finally:
        repo.close()

    second = commit_release_metadata(root, "T1", "Test <t@local>")
    assert second["ok"] is True and second["skipped"] is True


def test_update_remote_tracking_ref_keeps_git_status_clean(tmp_path: Path):
    root = tmp_path / "gitrepo"
    root.mkdir()
    porcelain.init(str(root))
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    porcelain.add(str(root), paths=["base.txt"])
    commit = porcelain.commit(
        str(root), message=b"baseline",
        author=b"Test <t@local>", committer=b"Test <t@local>",
    ).decode("ascii")

    first = update_remote_tracking_ref(root, commit, branch="master")
    assert first["ok"] is True and first["updated"] is True
    assert first["ref"] == "refs/remotes/origin/master"
    second = update_remote_tracking_ref(root, commit, branch="master")
    assert second["ok"] is True and second["updated"] is False

    repo = Repo(str(root))
    try:
        assert repo.refs[b"refs/remotes/origin/master"] == commit.encode("ascii")
        assert not porcelain.status(repo).unstaged
    finally:
        repo.close()

    bad = update_remote_tracking_ref(root, "", branch="master")
    assert bad["ok"] is False


def _fake_proc(payload: dict) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 0, stdout=json.dumps(payload, ensure_ascii=False), stderr="")


def test_finalize_with_git_auto_commit_off_succeeds_locally(tmp_path: Path, monkeypatch):
    root = _minimal_repo(tmp_path)
    monkeypatch.setattr(finalize_mod.cleanup, "post_task_cleanup", lambda _root: None)
    fake_release = {
        "ok": True,
        "action": "released",
        "release": {
            "train_id": "2026.12.16-1",
            "skill_version": "1.1.0",
            "git": {"commit": "", "tags": [], "note": "自动提交已关闭"},
        },
    }
    monkeypatch.setattr(finalize_mod, "_run_script", lambda *args, **kwargs: _fake_proc(fake_release))

    code, result = finalize_mod.finalize_task(root, note="git off 收尾", no_push=True, skip_index=True)
    assert code == 0 and result["ok"] is True
    assert result["metadata_commit"]["ok"] is True
    assert result["metadata_commit"]["skipped"] is True


def test_finalize_with_git_auto_commit_off_rejects_push(tmp_path: Path, monkeypatch):
    root = _minimal_repo(tmp_path)
    monkeypatch.setattr(finalize_mod.cleanup, "post_task_cleanup", lambda _root: None)
    fake_release = {
        "ok": True,
        "action": "released",
        "release": {"train_id": "T1", "skill_version": "1.1.0", "git": {"commit": ""}},
    }
    monkeypatch.setattr(finalize_mod, "_run_script", lambda *args, **kwargs: _fake_proc(fake_release))
    code, result = finalize_mod.finalize_task(root, note="git off 推送", no_push=False, skip_index=True)
    assert code == 1
    assert "--no-push" in str(result.get("error"))


def test_finalize_requires_git_commit_when_auto_commit_enabled(tmp_path: Path, monkeypatch):
    root = _minimal_repo(tmp_path)
    policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
    policy["git"].update({"mode": "auto", "auto_commit": True})
    (root / "versioning.json").write_text(json.dumps(policy, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(finalize_mod.cleanup, "post_task_cleanup", lambda _root: None)
    fake_release = {
        "ok": True,
        "action": "released",
        "release": {"train_id": "T1", "skill_version": "1.1.0", "git": {"commit": "", "note": "commit failed"}},
    }
    monkeypatch.setattr(finalize_mod, "_run_script", lambda *args, **kwargs: _fake_proc(fake_release))
    code, result = finalize_mod.finalize_task(root, note="commit 缺失", no_push=True, skip_index=True)
    assert code == 1
    assert "Git 提交缺失" in str(result.get("error"))


def test_finalize_does_not_trust_zero_exit_with_mismatch_publish(tmp_path: Path, monkeypatch):
    root = _minimal_repo(tmp_path)
    policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
    policy["git"].update({"mode": "auto", "auto_commit": True})
    (root / "versioning.json").write_text(json.dumps(policy, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(finalize_mod.cleanup, "post_task_cleanup", lambda _root: None)
    skip = {"ok": True, "action": "skip", "reason": "没有待发布变更片段"}
    mismatch = {"status": "mismatch", "summary": "校验未通过"}
    calls = {"n": 0}

    def fake_run(*args, **kwargs):
        calls["n"] += 1
        return _fake_proc(skip if calls["n"] == 1 else mismatch)

    monkeypatch.setattr(finalize_mod, "ensure_release_metadata", lambda *args, **kwargs: {"ok": True, "skipped": True})
    monkeypatch.setattr(finalize_mod, "_run_script", fake_run)
    code, result = finalize_mod.finalize_task(root, note="发布校验", no_push=False, skip_index=True)
    assert code == 1
    assert "status=mismatch" in str(result.get("error"))


def test_finalize_repairs_untracked_release_metadata_on_rerun(tmp_path: Path, monkeypatch):
    root = _minimal_repo(tmp_path)
    policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
    policy["git"].update({
        "mode": "auto", "auto_commit": True, "auto_tag": True,
        "author": "Test <t@local>",
    })
    (root / "versioning.json").write_text(json.dumps(policy, ensure_ascii=False), encoding="utf-8")
    porcelain.init(str(root))
    porcelain.add(str(root))
    porcelain.commit(str(root), message=b"baseline", author=b"Test <t@local>", committer=b"Test <t@local>")

    v = Versioning(root)
    target = root / "tas" / "__init__.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# release edit\n", encoding="utf-8")
    v.change("fix", "准备发布", files=["tas/__init__.py"])
    released = v.release(skip_gates=True)
    train = released["train_id"]
    rel_path = f"versioning/releases/{train}/git.json"
    assert (root / rel_path).is_file()
    assert porcelain.status(str(root)).untracked  # 模拟发布成功后补提交中断

    monkeypatch.setattr(finalize_mod.cleanup, "post_task_cleanup", lambda _root: None)
    skip = {"ok": True, "action": "skip", "reason": "没有待发布变更片段"}
    monkeypatch.setattr(finalize_mod, "_run_script", lambda *args, **kwargs: _fake_proc(skip))
    code, result = finalize_mod.finalize_task(root, note="重试补提交", no_push=True, skip_index=True)
    assert code == 0 and result["ok"] is True
    assert result["metadata_commit"]["skipped"] is False
    assert result["metadata_commit"]["verified_in_head"] is True
    assert ensure_release_metadata(root, train, str(v.skill_version()), "Test <t@local>")["skipped"] is True
    repo = Repo(str(root))
    try:
        assert not any(b"git.json" in path for path in porcelain.status(repo).untracked)
    finally:
        repo.close()


def test_ensure_release_metadata_reconstructs_missing_file_from_tags(tmp_path: Path):
    root = tmp_path / "gitrepo"
    root.mkdir()
    porcelain.init(str(root))
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    porcelain.add(str(root), paths=["base.txt"])
    release_commit = porcelain.commit(
        str(root), message=b"release", author=b"Test <t@local>", committer=b"Test <t@local>",
    ).decode("ascii")
    porcelain.tag_create(str(root), "v1.0.1", message=b"release", author=b"Test <t@local>")
    porcelain.tag_create(str(root), "train-T1", message=b"release", author=b"Test <t@local>")

    first = ensure_release_metadata(root, "T1", "1.0.1", "Test <t@local>")
    assert first["ok"] is True and first["skipped"] is False
    assert first["verified_in_head"] is True
    payload = json.loads((root / "versioning" / "releases" / "T1" / "git.json").read_text(encoding="utf-8"))
    assert payload["commit"] == release_commit
    assert sorted(payload["tags"]) == ["train-T1", "v1.0.1"]
    second = ensure_release_metadata(root, "T1", "1.0.1", "Test <t@local>")
    assert second["ok"] is True and second["skipped"] is True


def test_ensure_release_metadata_trusts_train_tag_when_version_did_not_bump(tmp_path: Path):
    root = tmp_path / "gitrepo"
    root.mkdir()
    porcelain.init(str(root))
    (root / "base.txt").write_text("old\n", encoding="utf-8")
    porcelain.add(str(root), paths=["base.txt"])
    old_commit = porcelain.commit(
        str(root), message=b"old", author=b"Test <t@local>", committer=b"Test <t@local>",
    ).decode("ascii")
    porcelain.tag_create(str(root), "v1.0.1", message=b"old", author=b"Test <t@local>")
    (root / "base.txt").write_text("new\n", encoding="utf-8")
    porcelain.add(str(root), paths=["base.txt"])
    new_commit = porcelain.commit(
        str(root), message=b"new", author=b"Test <t@local>", committer=b"Test <t@local>",
    ).decode("ascii")
    porcelain.tag_create(str(root), "train-T2", message=b"new", author=b"Test <t@local>")
    assert old_commit != new_commit

    result = ensure_release_metadata(root, "T2", "1.0.1", "Test <t@local>")
    assert result["ok"] is True and result["verified_in_head"] is True
    payload = json.loads((root / "versioning" / "releases" / "T2" / "git.json").read_text(encoding="utf-8"))
    assert payload["commit"] == new_commit
    assert payload["tags"] == ["train-T2"]
    mismatch = ensure_release_metadata(
        root, "T2", "1.0.1", "Test <t@local>", expected_commit=old_commit,
    )
    assert mismatch["ok"] is False


def test_ensure_release_metadata_fails_when_authoritative_tag_missing(tmp_path: Path):
    root = tmp_path / "gitrepo"
    root.mkdir()
    porcelain.init(str(root))
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    porcelain.add(str(root), paths=["base.txt"])
    porcelain.commit(str(root), message=b"base", author=b"Test <t@local>", committer=b"Test <t@local>")
    porcelain.tag_create(str(root), "v1.0.1", message=b"base", author=b"Test <t@local>")
    result = ensure_release_metadata(root, "T2", "1.0.1", "Test <t@local>")
    assert result["ok"] is False
    assert "train-T2" in str(result.get("error"))
    assert not (root / "versioning" / "releases" / "T2" / "git.json").exists()
    git_json = root / "versioning" / "releases" / "T2" / "git.json"
    git_json.parent.mkdir(parents=True)
    git_json.write_text('{"commit":"abc"}\n', encoding="utf-8")
    existing = ensure_release_metadata(root, "T2", "1.0.1", "Test <t@local>")
    assert existing["ok"] is False
    assert "train-T2" in str(existing.get("error"))


def test_commit_release_metadata_refuses_to_bundle_unrelated_staged_changes(tmp_path: Path):
    root = tmp_path / "gitrepo"
    root.mkdir()
    porcelain.init(str(root))
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    porcelain.add(str(root), paths=["base.txt"])
    porcelain.commit(str(root), message=b"base", author=b"Test <t@local>", committer=b"Test <t@local>")
    git_json = root / "versioning" / "releases" / "T1" / "git.json"
    git_json.parent.mkdir(parents=True)
    git_json.write_text('{"commit":"abc"}\n', encoding="utf-8")
    (root / "base.txt").write_text("staged edit\n", encoding="utf-8")
    porcelain.add(str(root), paths=["base.txt"])

    result = commit_release_metadata(root, "T1", "Test <t@local>")
    assert result["ok"] is False
    assert "夹带" in str(result.get("error"))
    repo = Repo(str(root))
    try:
        staged = porcelain.status(repo).staged
        staged_paths = [p.replace(b"\\", b"/") for group in staged.values() for p in group]
        assert b"base.txt" in staged_paths
        assert b"versioning/releases/T1/git.json" not in staged_paths
    finally:
        repo.close()
