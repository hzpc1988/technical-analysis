"""任务收尾自动化：自动登记改动与补提交发布元数据的离线回归。"""
from __future__ import annotations

from pathlib import Path

from dulwich import porcelain
from dulwich.repo import Repo

from scripts.finalize_task import (
    _extract_json,
    commit_release_metadata,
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
