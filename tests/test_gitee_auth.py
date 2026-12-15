"""Gitee 只读认证：凭据来源、请求头不泄露到 URL、401/403/429 错误处理回归。"""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest

from scripts import gitee_auth, publish_gitee, remote_pull, remote_status


class _Response:
    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return self._body


def _http_error(url: str, code: int, body: bytes = b"", headers: dict[str, str] | None = None):
    return urllib.error.HTTPError(url, code, "error", headers or {}, io.BytesIO(body))


def _auth_stub(source: str = "file:fake_credential.txt", token: str = "unit-test-token"):
    return {"user": "unit-user", "token": token, "source": source}


def test_parse_credential_formats():
    assert gitee_auth.parse_credential_text("https://u:p@gitee.com") == ("u", "p")
    assert gitee_auth.parse_credential_text("user:secret\n") == ("user", "secret")
    with pytest.raises(gitee_auth.GiteeAuthError):
        gitee_auth.parse_credential_text("not a credential")


def test_load_credentials_env_priority(tmp_path, monkeypatch):
    cred = tmp_path / "credential.txt"
    cred.write_text("file-user:file-token\n", encoding="utf-8")
    config = {"publish": {"gitee": {"credential_file": str(cred)}}}
    monkeypatch.setenv("GITEE_USER", "env-user")
    monkeypatch.setenv("GITEE_TOKEN", "env-token")
    assert gitee_auth.load_credentials(config, tmp_path) == ("env-user", "env-token", "env")


def test_load_credentials_file_and_explicit_anonymous_only_when_unconfigured(tmp_path, monkeypatch):
    monkeypatch.delenv("GITEE_TOKEN", raising=False)
    cred = tmp_path / "credential.txt"
    cred.write_text("https://u:tok@gitee.com\n", encoding="utf-8")
    config = {"publish": {"gitee": {"credential_file": "credential.txt"}}}
    assert gitee_auth.load_credentials(config, tmp_path) == ("u", "tok", "file:credential.txt")
    assert gitee_auth.load_credentials({"publish": {"gitee": {}}}, tmp_path, allow_missing=True) == (
        "", "", "anonymous",
    )
    missing = {"publish": {"gitee": {"credential_file": "missing.txt"}}}
    with pytest.raises(gitee_auth.GiteeAuthError):
        gitee_auth.load_credentials(missing, tmp_path, allow_missing=True)
    with pytest.raises(gitee_auth.GiteeAuthError):
        gitee_auth.load_credentials(missing, tmp_path)


def test_remote_status_uses_bearer_header_and_not_token_in_url(monkeypatch):
    monkeypatch.setattr(remote_status, "_cfg", lambda: {"owner": "o", "repo": "r", "branch": "master"})
    monkeypatch.setattr(remote_status, "_auth", lambda: _auth_stub())
    seen = []

    def fake_urlopen(req, timeout=0):
        seen.append(req)
        return _Response(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert remote_status._get("branches/master") == {"ok": True}
    assert len(seen) == 1
    assert seen[0].get_header("Authorization") == "Bearer unit-test-token"
    assert "unit-test-token" not in seen[0].full_url
    assert "access_token" not in seen[0].full_url
    assert seen[0].get_header("User-agent") == "TAS-RemoteStatus/2.0"


def test_remote_status_403_anonymous_is_not_retried_and_explains_quota(monkeypatch):
    monkeypatch.setattr(remote_status, "_cfg", lambda: {"owner": "o", "repo": "r", "branch": "master"})
    monkeypatch.setattr(remote_status, "_auth", lambda: _auth_stub("anonymous", ""))
    calls = []

    def fake_urlopen(req, timeout=0):
        calls.append(req)
        raise _http_error(req.full_url, 403, b"Forbidden (Rate Limit Exceeded)")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(remote_status.time, "sleep", lambda _s: pytest.fail("403 不应立即重试"))
    with pytest.raises(remote_status.GiteeReadError) as exc:
        remote_status._get("branches/master")
    assert exc.value.status == 403
    assert len(calls) == 1
    text = str(exc.value)
    assert "匿名额度" in text and "Rate Limit Exceeded" in text
    assert "unit-test-token" not in text


def test_remote_status_401_authenticated_reports_invalid_token(monkeypatch):
    monkeypatch.setattr(remote_status, "_cfg", lambda: {"owner": "o", "repo": "r", "branch": "master"})
    monkeypatch.setattr(remote_status, "_auth", lambda: _auth_stub())
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: (_ for _ in ()).throw(_http_error(req.full_url, 401, b"bad credentials")))
    with pytest.raises(remote_status.GiteeReadError) as exc:
        remote_status._get("branches/master")
    assert exc.value.status == 401
    assert "令牌无效" in str(exc.value)
    assert "unit-test-token" not in str(exc.value)


def test_remote_status_429_retries_only_transient(monkeypatch):
    monkeypatch.setattr(remote_status, "_cfg", lambda: {"owner": "o", "repo": "r", "branch": "master"})
    monkeypatch.setattr(remote_status, "_auth", lambda: _auth_stub())
    calls = []
    sleeps = []

    def fake_urlopen(req, timeout=0):
        calls.append(req)
        if len(calls) == 1:
            raise _http_error(req.full_url, 429, b"slow down", {"Retry-After": "0"})
        return _Response(b'{"ok": true}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(remote_status.time, "sleep", lambda seconds: sleeps.append(seconds))
    assert remote_status._get("branches/master") == {"ok": True}
    assert len(calls) == 2 and sleeps == [0.0]


def test_remote_snapshot_reports_authenticated_mode(monkeypatch):
    monkeypatch.setattr(remote_status, "_cfg", lambda: {"owner": "o", "repo": "r", "branch": "master"})
    monkeypatch.setattr(remote_status, "_auth", lambda: _auth_stub())
    monkeypatch.setattr(remote_status, "release_paths", lambda: set())

    def fake_get(path, **_kwargs):
        if path.startswith("branches/"):
            return {"commit": {"sha": "abc123"}}
        if path.startswith("git/trees/"):
            return {"tree": [{"type": "blob", "path": "README.md", "sha": "blobsha", "size": 1}]}
        if path.startswith("contents/VERSION"):
            return {"content": "Mi4yNi4xCg=="}
        raise AssertionError(path)

    monkeypatch.setattr(remote_status, "_get", fake_get)
    remote = remote_status.remote_snapshot()
    assert remote["auth_source"] == "file:fake_credential.txt"
    assert remote["authenticated"] is True
    assert remote["version"] == "2.26.1"
    result = remote_status.compare({"sha": "abc123", "version": "2.26.1", "tree": {"README.md": "blobsha"}}, remote)
    assert result["in_sync"] is True and result["remote_authenticated"] is True
    assert result["remote_auth"] == "file:fake_credential.txt"


def test_publish_gitee_api_uses_header_not_query_token(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout=0):
        seen.append(req)
        return _Response(b'{"ok": true}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    api = publish_gitee.GiteeApi("unit-test-token", owner="o", repo="r")
    assert api._get("branches/master") == {"ok": True}
    assert seen[0].get_header("Authorization") == "Bearer unit-test-token"
    assert "unit-test-token" not in seen[0].full_url
    assert "access_token" not in seen[0].full_url


def test_remote_pull_download_uses_auth_header(monkeypatch):
    expected = gitee_auth.parse_credential_text("u:unit-test-token")[1]
    data = b"raw-body"
    seen = []

    def fake_urlopen(req, timeout=0):
        seen.append(req)
        return _Response(data)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(remote_pull, "_auth_headers", lambda: {"Authorization": "Bearer " + expected})
    monkeypatch.setattr(remote_pull, "_raw_url", lambda sha, rel: "https://gitee.example/raw/" + rel)
    got = remote_pull._download("sha", "dir/file.txt", remote_status._blob_sha(data))
    assert got == data
    assert seen[0].get_header("Authorization") == "Bearer unit-test-token"
    assert "unit-test-token" not in seen[0].full_url


def test_all_gitee_http_callers_use_single_auth_layer():
    """结构性守卫：任何新增 Gitee HTTP 调用必须走 gitee_auth，禁止重新裸奔匿名。"""
    scripts_dir = remote_status.ROOT / "scripts"
    callers = {
        "remote_status.py": ("from scripts.gitee_auth import", "authorization_headers"),
        "remote_pull.py": ("_auth_headers",),
        "publish_gitee.py": ("from scripts.gitee_auth import", "authorization_headers"),
        "sync_apply.py": ("from scripts.gitee_auth import", "load_credentials"),
    }
    for name, required in callers.items():
        text = (scripts_dir / name).read_text(encoding="utf-8")
        assert all(token in text for token in required), f"{name} 必须统一用 gitee_auth 认证"
    for path in scripts_dir.glob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "gitee.com" in text and ("urlopen" in text or "urllib.request" in text):
            assert "gitee_auth" in text or "_auth_headers" in text, f"{path.name} 直接访问 Gitee 但未走统一认证"
        assert "access_token=" not in text, f"{path.name} 不得把令牌放进 URL"


def test_sync_apply_credentials_uses_shared_loader(tmp_path, monkeypatch):
    from scripts import sync_apply
    monkeypatch.delenv("GITEE_TOKEN", raising=False)
    monkeypatch.setattr(sync_apply, "ROOT", tmp_path)
    cred = tmp_path / "credential.txt"
    cred.write_text("sync-user:sync-token\n", encoding="utf-8")
    (tmp_path / "versioning.json").write_text(
        json.dumps({"publish": {"gitee": {"credential_file": str(cred)}}}), encoding="utf-8"
    )
    assert sync_apply._credentials() == ("sync-user", "sync-token", "file:credential.txt")
