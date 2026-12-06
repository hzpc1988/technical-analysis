#!/usr/bin/env python3
"""只读远端状态：本地 HEAD/工作区 vs Gitee 远端代码树。

不写任何文件。默认匿名读 Gitee API；不打印 token。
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
from typing import Any, Dict, Iterable, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SKIP_PARTS = {
    ".git", "__pycache__", ".pytest_cache", ".pytest_tmp", "reports", "cache",
    "tdx_financial_cache", "reports_realtime", "reports_atlas", "reports_screen",
    "_sync_conflicts", ".mypy_cache", ".ruff_cache",
}
SKIP_SUFFIXES = (".pyc", ".log")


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


def _get(path: str, *, raw: bool = False, base: str = "https://gitee.com/api/v5", timeout: float = 25.0) -> Any:
    url = f"{base}/repos/{_cfg()['owner']}/{_cfg()['repo']}/{path}"
    sep = "&" if "?" in url else "?"
    url = url + sep + "_=" + str(int(time.time() * 1000))
    req = urllib.request.Request(url, headers={"User-Agent": "TAS-RemoteStatus/1.0", "Cache-Control": "no-cache"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                data = response.read()
                return data if raw else json.loads(data)
        except (urllib.error.URLError, urllib.error.HTTPError) as exc:
            if attempt == 2:
                raise RuntimeError(f"Gitee 读取失败：{type(exc).__name__}: {exc}") from exc
            time.sleep(0.8 * (attempt + 1))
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
    return {"sha": sha, "branch": branch, "tree": tree, "version": version}


def local_snapshot() -> Dict[str, Any]:
    from scripts.publish_gitee import local_head_info

    head = local_head_info(ROOT)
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
        print(f"落后/不同 {result['behind_count']} 个文件；本地新增 {result['ahead_count']} 个文件")
        for p in result["behind"][:20]:
            print("  远端有/本地无或不同:", p)
        for p in result["ahead"][:20]:
            print("  本地新增:", p)
        print("→ 已一致" if result["in_sync"] else "→ 需要 pull 或 push")
    return 0 if result["in_sync"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
