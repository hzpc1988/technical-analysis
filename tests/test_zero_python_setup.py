"""零 Python bootstrapper 组件：逐文件安装/副本安全/令牌私密导入/换机提醒。"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.parse
import urllib.request

import pytest

import remote_sync
from scripts import configure_gitee_token, gitee_auth, setup_reminder

ROOT = remote_sync.Path(__file__).resolve().parents[1]


def _blob(data: bytes) -> str:
    return remote_sync.git_blob_sha(data)


def _minimal_remote():
    version = b"9.9.9\n"
    hello = b"hello tas\n"
    files = {"VERSION": version, "hello.txt": hello}
    manifest_files = {
        name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        for name, data in files.items()
    }
    manifest = json.dumps({"files": manifest_files}, ensure_ascii=False).encode()
    current = json.dumps({"current_path": "versioning/releases/test"}).encode()
    files["versioning/current.json"] = current
    files["versioning/releases/test/manifest.json"] = manifest
    tree = {name: {"sha": _blob(data), "size": len(data)} for name, data in files.items()}
    return files, tree


def _fake_network(monkeypatch, files, tree, sha="a" * 40):
    monkeypatch.setattr(remote_sync, "snapshot", lambda branch, token: {"sha": sha, "branch": branch, "tree": tree})

    def fake_http(url, token="", *, raw=False, timeout=45, retries=6):
        assert raw is True
        marker = f"/raw/{sha}/"
        rel = urllib.parse.unquote(url.split(marker, 1)[1])
        return files[rel]

    monkeypatch.setattr(remote_sync, "_http", fake_http)


def test_remote_sync_installs_per_file_verified_and_tracks_state(tmp_path, monkeypatch):
    files, tree = _minimal_remote()
    _fake_network(monkeypatch, files, tree)
    dest = tmp_path / "installed"
    state = remote_sync.install(dest, workers=2)
    assert state["status"] == "installed" and state["version"] == "9.9.9"
    assert state["files"] == {k: v["sha"] for k, v in tree.items()}
    assert state["release_files_verified"] == 2
    assert (dest / "hello.txt").read_bytes() == b"hello tas\n"
    assert remote_sync.verify_release(dest) == 2
    # 篡改远端内容（blob sha 不符）必须失败且不写状态成功
    bad_files = dict(files)
    bad_files["hello.txt"] = b"tampered\n"
    bad_tree = dict(tree)
    bad_tree["hello.txt"] = {"sha": _blob(b"expected-different\n"), "size": len(b"expected-different\n")}
    _fake_network(monkeypatch, bad_files, bad_tree, sha="b" * 40)
    # 目标已等于旧远端，但新远端树 sha 声称内容不同：下载后逐文件校验应失败
    with pytest.raises(remote_sync.SyncError):
        remote_sync.install(dest, workers=1)
    failed_state = json.loads((dest / ".tas_install.json").read_text(encoding="utf-8"))
    assert failed_state["status"] == "installing"
    assert failed_state["sha"] == "b" * 40


def test_remote_sync_refuses_foreign_nonempty_dest_and_local_edits(tmp_path, monkeypatch):
    files, tree = _minimal_remote()
    _fake_network(monkeypatch, files, tree)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "important.txt").write_text("do not overwrite", encoding="utf-8")
    with pytest.raises(remote_sync.SyncError):
        remote_sync.install(foreign)
    dest = tmp_path / "installed"
    remote_sync.install(dest, workers=1)
    (dest / "hello.txt").write_text("local edit", encoding="utf-8")
    with pytest.raises(remote_sync.SyncError):
        remote_sync.install(dest, workers=1)
    # --force 才覆盖已安装副本中的本地修改
    remote_sync.install(dest, workers=1, force=True)
    assert (dest / "hello.txt").read_bytes() == b"hello tas\n"
    with pytest.raises(remote_sync.SyncError):
        remote_sync._safe_rel("../escape")


def test_gitee_token_import_private_outside_repo_and_not_printed(tmp_path, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "versioning.json").write_text(
        json.dumps({"publish": {"gitee": {"credential_file": "../_secrets/gitee_credential.txt"}}}),
        encoding="utf-8",
    )
    secret = "unit_secret_value_not_real"
    source = tmp_path / "private-token.txt"
    source.write_text(f"alice:{secret}\n", encoding="utf-8")
    target = configure_gitee_token.configure(repo, source)
    assert target == (tmp_path / "_secrets" / "gitee_credential.txt").resolve()
    assert target.read_text(encoding="utf-8") == f"https://alice:{secret}@gitee.com\n"
    assert gitee_auth.parse_credential_text(target.read_text(encoding="utf-8"))[1] == secret
    rc = configure_gitee_token.main(["--repo", str(repo), "--source", str(source)])
    assert rc == 0
    assert secret not in capsys.readouterr().out
    inside = tmp_path / "repo" / "credential.txt"
    with pytest.raises(configure_gitee_token.TokenConfigError):
        configure_gitee_token.configure(repo, source, dest=str(inside))
    with pytest.raises(configure_gitee_token.TokenConfigError):
        configure_gitee_token.parse_source("not a valid token")


def test_reminder_prints_once_per_environment(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "versioning.json").write_text(json.dumps({"publish": {"gitee": {}}}), encoding="utf-8")
    monkeypatch.setenv("TAS_TDX_ROOT", str(tmp_path / "no-tdx"))
    monkeypatch.delenv("GITEE_TOKEN", raising=False)
    monkeypatch.delenv("GITEE_USER", raising=False)
    first = setup_reminder.maybe_remind(repo)
    out1 = capsys.readouterr().out
    assert first["shown"] is True
    assert "安装通达信" in out1 and "Gitee 令牌" in out1
    state = remote_sync.Path(first["state_path"])
    assert state.is_file() and (repo / ".git" / "tas_runtime") in state.parents
    second = setup_reminder.maybe_remind(repo)
    assert second["shown"] is False
    assert capsys.readouterr().out == ""


def test_installed_copy_read_anonymous_only_for_sync_install_state(tmp_path, monkeypatch):
    missing = {"publish": {"gitee": {"credential_file": "missing.txt"}}}
    with pytest.raises(gitee_auth.GiteeAuthError):
        gitee_auth.load_credentials(missing, tmp_path, allow_missing=True)
    assert gitee_auth.load_credentials(
        missing, tmp_path, allow_missing=True, allow_missing_file=True
    ) == ("", "", "anonymous:installed-copy")


def test_setup_script_and_versioning_guards():
    text = (ROOT / "setup.ps1").read_text(encoding="utf-8-sig")
    for needle in (
        "IgnoreSystemPython", "DiscoverOnly", "GiteeTokenFile", "RuntimeDir",
        "7b7923ff0183a8b8fca90f6047184b419b108cb437f75fc1c002f9d2f8bcec16",
        "9655943313a94722b7774661c21049070f6bbb0a1516bf02f7c8d5d9201514cd",
        "062d34222ad13e0cc312a4c02d73f059e86a4acbfbdea8f8f76b28c99f306922",
        "708e7481cc80179af0e556bbf0cc00b8444c7321e2700b8d8580231d13017248",
        "TAS_PIP_NO_BUILD_ISOLATION",
        "remote_sync.py", "bootstrap_env.py", "bootstrap_baseline.py",
        "setup_reminder.py", "configure_gitee_token.py", "BOOTSTRAP_OK",
    ):
        assert needle in text
    policy = json.loads((ROOT / "versioning.json").read_text(encoding="utf-8"))
    assert "setup.ps1" in policy["files"]["explicit"]
    assert "remote_sync.py" in policy["files"]["explicit"]


def test_remote_sync_auth_header_not_url(monkeypatch):
    monkeypatch.setenv("GITEE_TOKEN", "unit-bootstrap-token")
    seen = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b"ok"

    def fake_urlopen(request, timeout=0):
        seen.append(request)
        return Response()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    token = remote_sync._read_bootstrap_token()
    assert token == "unit-bootstrap-token"
    assert remote_sync._http("https://gitee.com/example", token, raw=True, retries=1) == b"ok"
    assert seen[0].get_header("Authorization") == "Bearer unit-bootstrap-token"
    assert "unit-bootstrap-token" not in seen[0].full_url
    assert "access_token" not in seen[0].full_url
