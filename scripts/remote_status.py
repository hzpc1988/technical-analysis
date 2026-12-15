#!/usr/bin/env python3
"""只读远端状态：本地 HEAD/工作区 vs Gitee 远端代码树。

不写任何文件。优先用 GITEE_TOKEN 或本地凭据文件的私人令牌认证（提升 Gitee API 额度），
只有未配置凭据时才退回匿名公共额度；任何路径都不打印 token。
退出码：0 一致；1 有差异；2 读取失败。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(ROOT)

from scripts.gitee_auth import (  # noqa: E402
    GiteeAuthError,
    authorization_headers,
    load_credentials,
)

SKIP_PARTS = {
    ".git", "__pycache__", ".pytest_cache", ".pytest_tmp", "reports", "cache",
    "tdx_financial_cache", "reports_realtime", "reports_atlas", "reports_screen",
    "_sync_conflicts", ".mypy_cache", ".ruff_cache",
}
SKIP_SUFFIXES = (".pyc", ".log")
RETRYABLE_HTTP = {429, 500, 502, 503, 504}
_AUTH_CACHE: Optional[Dict[str, str]] = None


class GiteeReadError(RuntimeError):
    """Gitee API 读取失败，带状态码/错误分类/当前认证方式（无令牌内容）。"""

    def __init__(self, status: Optional[int], kind: str, message: str, *, body: str = ""):
        self.status = status
        self.kind = kind
        self.body = body
        super().__init__(message)


def _cfg() -> Dict[str, str]:
    payload = json.loads((ROOT / "versioning.json").read_text(encoding="utf-8"))
    gitee = ((payload.get("publish") or {}).get("gitee") or {})
    remote = str(gitee.get("remote") or "")
    owner = str(gitee.get("owner") or "")
    repo = str(gitee.get("repo") or "")
    branch = str(gitee.get("branch") or "master")
    if not (remote and owner and repo):
        raise RuntimeError("versioning.json 缺少 publish.gitee.remote/owner/repo")
    return {"remote": remote, "owner": owner, "repo": repo, "branch": branch}


def _auth() -> Dict[str, str]:
    """读取一次认证信息（仅内存缓存）；source ∈ env / file:<name> / anonymous。"""
    global _AUTH_CACHE
    if _AUTH_CACHE is None:
        payload = json.loads((ROOT / "versioning.json").read_text(encoding="utf-8"))
        try:
            installed_copy = (ROOT / ".tas_install.json").is_file()
            user, token, source = load_credentials(
                payload, ROOT, allow_missing=True, allow_missing_file=installed_copy
            )
        except GiteeAuthError as exc:
            raise GiteeReadError(None, "auth_config", f"Gitee 凭据配置错误：{exc}") from exc
        _AUTH_CACHE = {"user": user, "token": token, "source": source}
    return _AUTH_CACHE


def _reset_auth_cache() -> None:
    """测试/嵌入调用在环境变量或凭据文件改变后清除认证缓存。"""
    global _AUTH_CACHE
    _AUTH_CACHE = None


def _auth_headers() -> Dict[str, str]:
    """认证请求头；返回含令牌，调用方/日志绝不能打印或持久化。"""
    return authorization_headers(_auth()["token"])


def _http_error_detail(exc: urllib.error.HTTPError) -> tuple[str, str, Optional[int]]:
    """返回 (kind, 清理后的响应体摘要, Retry-After秒)；不包含请求头或令牌。"""
    detail = ""
    try:
        detail = " ".join(exc.read(600).decode("utf-8", "replace").split())[:300]
    except Exception:  # noqa: BLE001
        pass
    kind = "rate_limit" if exc.code in (403, 429) else ("auth" if exc.code == 401 else "http")
    retry_after: Optional[int] = None
    try:
        raw = exc.headers.get("Retry-After") if exc.headers is not None else None
        if raw is not None:
            retry_after = max(0, min(10, int(raw)))
    except (TypeError, ValueError):
        retry_after = None
    return kind, detail, retry_after


def _get(path: str, *, raw: bool = False, base: str = "https://gitee.com/api/v5", timeout: float = 25.0) -> Any:
    url = f"{base}/repos/{_cfg()['owner']}/{_cfg()['repo']}/{path}"
    auth = _auth()
    headers = {"User-Agent": "TAS-RemoteStatus/2.0", "Cache-Control": "no-cache", "Accept": "application/json"}
    headers.update(authorization_headers(auth["token"]))
    req = urllib.request.Request(url, headers=headers)
    source = auth["source"]
    authenticated = not source.startswith("anonymous")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                data = response.read()
                return data if raw else json.loads(data)
        except urllib.error.HTTPError as exc:
            kind, detail, retry_after = _http_error_detail(exc)
            if exc.code in (401, 403):
                if exc.code == 401:
                    hint = "认证失败：Gitee 令牌无效或权限不足，请更新本地有效令牌。"
                    if not authenticated:
                        hint = "Gitee 返回 401：未认证或令牌无效。"
                elif authenticated:
                    hint = "Gitee 已拒绝对认证请求的访问（可能是令牌权限/WAF/服务端限流，不是匿名额度）；检查凭据权限或稍后重试。"
                else:
                    hint = "Gitee 拒绝匿名只读请求（可能是匿名额度用尽/限流或 WAF）；请配置 GITEE_TOKEN 或有效凭据文件。"
                suffix = f"：{detail}" if detail else ""
                raise GiteeReadError(
                    exc.code,
                    kind,
                    f"Gitee API 读取失败：HTTP {exc.code}（认证={source}）。{hint}{suffix}",
                    body=detail,
                ) from exc
            if exc.code in RETRYABLE_HTTP and attempt < 2:
                delay = retry_after if retry_after is not None else 0.8 * (attempt + 1)
                time.sleep(min(10.0, max(0.0, float(delay))))
                continue
            suffix = f"：{detail}" if detail else ""
            raise GiteeReadError(
                exc.code, kind,
                f"Gitee API 读取失败：HTTP {exc.code}（认证={source}）{suffix}",
                body=detail,
            ) from exc
        except urllib.error.URLError as exc:
            if attempt < 2:
                time.sleep(0.8 * (attempt + 1))
                continue
            raise GiteeReadError(None, "network", f"Gitee 网络读取失败（认证={source}）：{type(exc).__name__}: {exc}") from exc
    raise RuntimeError("unreachable")


def _blob_sha(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def release_paths() -> set[str]:
    """当前发布清单范围；status/pull 只比对发布文件，不把历史遗留文件算成差异。"""
    try:
        current = json.loads((ROOT / "versioning/current.json").read_text(encoding="utf-8"))
        manifest_path = ROOT / str(current.get("current_path") or "") / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return {str(p) for p in (manifest.get("files") or {})}
    except Exception:
        return set()


def _skip(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    return any(p in SKIP_PARTS for p in parts) or rel.endswith(SKIP_SUFFIXES)


def remote_snapshot(branch: str | None = None) -> Dict[str, Any]:
    cfg = _cfg()
    auth = _auth()
    branch = branch or cfg["branch"]
    branch_payload = _get(f"branches/{urllib.parse.quote(branch)}")
    sha = str((branch_payload.get("commit") or {}).get("sha") or "")
    if not sha:
        raise RuntimeError(f"远端分支 {branch} 没有 commit")
    tree_payload = _get(f"git/trees/{sha}?recursive=1")
    tree = {
        str(item["path"]): {"sha": str(item.get("sha", "")), "size": int(item.get("size") or 0)}
        for item in (tree_payload.get("tree") or [])
        if item.get("type") == "blob" and not _skip(str(item.get("path", "")))
    }
    scope = release_paths()
    if scope:
        tree = {k: v for k, v in tree.items() if k in scope}
    version = ""
    try:
        content = _get(f"contents/VERSION?ref={urllib.parse.quote(sha)}")
        version = base64.b64decode(content.get("content") or "").decode("utf-8").strip()
    except Exception:
        pass
    return {
        "sha": sha,
        "branch": branch,
        "tree": tree,
        "version": version,
        "auth_source": auth["source"],
        "authenticated": not auth["source"].startswith("anonymous"),
    }


def local_snapshot() -> Dict[str, Any]:
    from scripts.publish_gitee import local_head_info

    state_path = ROOT / ".tas_install.json"
    try:
        head = local_head_info(ROOT)
    except Exception:
        if not state_path.is_file():
            raise
        state = json.loads(state_path.read_text(encoding="utf-8"))
        head = {"head": str(state.get("sha") or ""), "branch": str(state.get("branch") or "")}
    if not head.get("head") and state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        head = {"head": str(state.get("sha") or ""), "branch": str(state.get("branch") or "")}
    files: Dict[str, str] = {}
    scope = release_paths()
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        if _skip(rel) or (scope and rel not in scope):
            continue
        files[rel] = _blob_sha(path.read_bytes())
    version = ""
    try:
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return {"sha": head.get("head", ""), "branch": head.get("branch", ""), "tree": files, "version": version}


def compare(local: Dict[str, Any], remote: Dict[str, Any]) -> Dict[str, Any]:
    behind = sorted(p for p in remote["tree"] if local["tree"].get(p) != remote["tree"][p]["sha"])
    ahead = sorted(p for p in local["tree"] if p not in remote["tree"])
    return {
        "in_sync": local["sha"] == remote["sha"] and not behind,
        "local_head": local["sha"],
        "remote_head": remote["sha"],
        "local_version": local["version"],
        "remote_version": remote["version"],
        "behind": behind,
        "ahead": ahead,
        "behind_count": len(behind),
        "ahead_count": len(ahead),
        "remote_auth": remote.get("auth_source", ""),
        "remote_authenticated": bool(remote.get("authenticated", False)),
    }


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="remote_status")
    ap.add_argument("--branch", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(list(argv) if argv is not None else None)
    try:
        remote = remote_snapshot(args.branch)
        local = local_snapshot()
        result = compare(local, remote)
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"远端 {result['remote_version'] or '?'} @ {result['remote_head'][:12]}")
        print(f"本地 {result['local_version'] or '?'} @ {result['local_head'][:12]}")
        mode = "已认证" if result.get("remote_authenticated") else "匿名（公共低额度）"
        print(f"Gitee 读取认证：{mode}（{result.get('remote_auth') or 'unknown'}）")
        print(f"落后/不同 {result['behind_count']} 个文件；本地新增 {result['ahead_count']} 个文件")
        for p in result["behind"][:20]:
            print("  远端有/本地无或不同:", p)
        for p in result["ahead"][:20]:
            print("  本地新增:", p)
        print("→ 已一致" if result["in_sync"] else "→ 需要 pull 或 push")
    return 0 if result["in_sync"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
