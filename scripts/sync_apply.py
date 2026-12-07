#!/usr/bin/env python3
"""安全对齐：把远端更新的发布版本 fast-forward 到本地；不做 force，不自动合并分叉。

用法：
  python scripts/sync_apply.py --check       # 只判断，不改
  python scripts/sync_apply.py --apply       # 仅当远端是本地后代且工作区干净
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.remote_status import _cfg, local_snapshot, remote_snapshot


def _credentials() -> tuple[str, str, str]:
    cfg = json.loads((ROOT / "versioning.json").read_text(encoding="utf-8"))
    remote_cfg = ((cfg.get("publish") or {}).get("gitee") or {})
    user = (os.environ.get("GITEE_USER") or "").strip()
    token = (os.environ.get("GITEE_TOKEN") or "").strip()
    if token:
        return user, token, "env"
    path = Path(str(remote_cfg.get("credential_file") or ""))
    if not path.is_absolute():
        path = (ROOT / path).resolve()
    text = path.read_text(encoding="utf-8").strip()
    match = re.search(r"https://([^:]+):([^@]+)@gitee\.com", text)
    if not match:
        raise RuntimeError("无法解析 Gitee 凭据")
    return match.group(1), match.group(2), f"file:{path.name}"


def _fetch(remote_sha: str) -> None:
    from dulwich import porcelain
    from dulwich.repo import Repo

    cfg = _cfg()
    user, token, _ = _credentials()
    repo = Repo(str(ROOT))
    try:
        porcelain.fetch(repo, cfg["remote"], username=user, password=token, quiet=True)
    finally:
        repo.close()


def _head() -> str:
    from scripts.publish_gitee import local_head_info

    return str(local_head_info(ROOT).get("head") or "")


def _is_ancestor(local_head: str, remote_head: str) -> bool:
    from dulwich.repo import Repo

    repo = Repo(str(ROOT))
    try:
        for entry in repo.get_walker(include=[remote_head.encode()]):
            if entry.commit.id.decode() == local_head:
                return True
        return False
    finally:
        repo.close()


def _tracked_dirty() -> list[str]:
    """只检查被 git 跟踪的文件，避免 reports/cache 未跟踪文件阻塞。"""
    from dulwich.repo import Repo

    repo = Repo(str(ROOT))
    try:
        index = repo.open_index()
        head = repo[repo.head()]
        tree = repo[head.tree]
        dirty = []
        for entry in index.iteritems():
            path = entry.path.decode("utf-8")
            disk = ROOT / path
            if not disk.exists():
                dirty.append(path)
                continue
            from scripts.publish_gitee import local_git_blob_sha1

            if local_git_blob_sha1(disk) != entry.sha.decode():
                dirty.append(path)
        return dirty
    finally:
        repo.close()


def plan(remote: Dict[str, Any], local: Dict[str, Any]) -> Dict[str, Any]:
    local_head = local["sha"]
    remote_head = remote["sha"]
    if local_head == remote_head:
        return {"action": "none", "reason": "already_synced", "local": local, "remote": remote}
    fetched = False
    try:
        _fetch(remote_head)
        fetched = True
        ancestor = _is_ancestor(local_head, remote_head)
    except Exception as exc:  # noqa: BLE001
        return {"action": "stop", "reason": f"fetch_failed:{type(exc).__name__}:{exc}", "local": local, "remote": remote}
    if not ancestor:
        return {"action": "stop", "reason": "not_fast_forward", "local": local, "remote": remote, "fetched": fetched}
    local_version = local.get("version") or ""
    remote_version = remote.get("version") or ""
    try:
        if tuple(int(x) for x in remote_version.split(".")) <= tuple(int(x) for x in local_version.split(".")):
            return {"action": "stop", "reason": "remote_not_newer", "local": local, "remote": remote, "fetched": fetched}
    except ValueError:
        return {"action": "stop", "reason": "invalid_version", "local": local, "remote": remote, "fetched": fetched}
    dirty = _tracked_dirty()
    if dirty:
        return {"action": "stop", "reason": "worktree_dirty", "dirty": dirty, "local": local, "remote": remote, "fetched": fetched}
    return {"action": "apply", "reason": "fast_forward", "local": local, "remote": remote, "fetched": fetched}


def apply(remote: Dict[str, Any]) -> int:
    from dulwich import porcelain
    from dulwich.repo import Repo

    old_head = _head()
    repo = Repo(str(ROOT))
    try:
        repo.refs[b"refs/heads/master"] = remote["sha"].encode()
        porcelain.reset(repo, "hard", remote["sha"].encode())
    finally:
        repo.close()
    # 应用后跑完整门禁；失败恢复到旧 HEAD。
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "ci_check.py")],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
    )
    if result.returncode != 0:
        repo = Repo(str(ROOT))
        try:
            repo.refs[b"refs/heads/master"] = old_head.encode()
            porcelain.reset(repo, "hard", old_head.encode())
        finally:
            repo.close()
        print(result.stdout[-2000:])
        print(result.stderr[-1000:], file=sys.stderr)
        print(f"[回滚] 新版本门禁失败，已恢复到 {old_head[:12]}")
        return 1
    print(f"[完成] 已 fast-forward 到 {remote['sha'][:12]}（{remote.get('version')}）")
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sync_apply")
    ap.add_argument("--branch", default=None)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(list(argv) if argv is not None else None)
    remote = remote_snapshot(args.branch)
    local = local_snapshot()
    result = plan(remote, local)
    print(json.dumps({"action": result["action"], "reason": result["reason"], "local": local["sha"][:12], "remote": remote["sha"][:12], "versions": [local.get("version"), remote.get("version")]}, ensure_ascii=False))
    if result["action"] == "none":
        return 0
    if result["action"] == "stop":
        print(f"停止：{result['reason']}", file=sys.stderr)
        return 1
    if args.apply:
        return apply(remote)
    print("可安全 fast-forward；确认后运行 --apply")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
