#!/usr/bin/env python3
""" staged pull：把远端发布清单中变化的文件拉到 staging，不直接改工作树。

安全边界：
- 只处理当前发布清单内的代码/文档/spec/tests；
- 跳过 reports/cache/data；
- 下载后逐文件校验 git blob sha；
- 本地有未提交修改时拒绝覆盖，只列冲突；
- 默认只写 staging；确认 staging 后再人工同步。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.remote_status import _auth_headers, _cfg, _get, _blob_sha, compare, local_snapshot, remote_snapshot


def _raw_url(sha: str, rel: str) -> str:
    cfg = _cfg()
    owner, repo = urllib.parse.quote(cfg["owner"]), urllib.parse.quote(cfg["repo"])
    return f"https://gitee.com/{owner}/{repo}/raw/{urllib.parse.quote(sha)}/{urllib.parse.quote(rel)}"


def _download(sha: str, rel: str, expected: str, timeout: float = 30.0) -> bytes:
    headers = {"User-Agent": "TAS-RemotePull/1.0", "Cache-Control": "no-cache", **_auth_headers()}
    req = urllib.request.Request(_raw_url(sha, rel), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        data = response.read()
    if _blob_sha(data) != expected:
        raise RuntimeError(f"{rel}: 下载内容 sha 与远端 tree 不一致")
    return data


def _local_modified(rel: str) -> bool:
    """本地工作区文件是否不同于本地 HEAD；是则不能覆盖。"""
    try:
        from dulwich.repo import Repo
        from scripts.remote_status import _blob_sha as blob
        repo = Repo(str(ROOT))
        head = repo.head()
        commit = repo[head]
        tree = repo[commit.tree]
        parts = rel.split("/")
        current = tree
        for part in parts:
            entry = next((e for e in current.iteritems() if e.path == part.encode("utf-8")), None)
            if entry is None:
                return False
            if part == parts[-1]:
                return blob((ROOT / rel).read_bytes()) != entry.sha.decode()
            current = repo[entry.sha]
        return False
    except Exception:
        return True


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="remote_pull")
    ap.add_argument("--branch", default=None)
    ap.add_argument("--staging", default=str(ROOT / "reports" / "sync_staging"))
    args = ap.parse_args(list(argv) if argv is not None else None)
    try:
        remote = remote_snapshot(args.branch)
        local = local_snapshot()
        diff = compare(local, remote)
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if diff["in_sync"]:
        print("本地与远端发布清单一致，无需拉取。")
        return 0
    changed: List[str] = list(diff["behind"])
    conflicts = [rel for rel in changed if (ROOT / rel).exists() and _local_modified(rel)]
    if conflicts:
        print("发现本地未提交修改，拒绝覆盖：")
        for rel in conflicts:
            print("  冲突:", rel)
        return 1
    staging = Path(args.staging) / remote["sha"]
    staging.mkdir(parents=True, exist_ok=True)
    saved = []
    for rel in changed:
        data = _download(remote["sha"], rel, remote["tree"][rel]["sha"])
        target = staging / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tas-pull-", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        saved.append(rel)
    (staging / "manifest.json").write_text(
        json.dumps({"remote_sha": remote["sha"], "remote_version": remote["version"], "files": saved}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"已拉到 staging：{staging}")
    print(f"远端 {remote['version']} @ {remote['sha'][:12]}；文件 {len(saved)} 个")
    print("审查 staging 后再人工同步；本工具不直接改工作树。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
