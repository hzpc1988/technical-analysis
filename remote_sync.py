#!/usr/bin/env python3
r"""TAS 零 Git 安装/更新通道：从 Gitee 公开提交树逐文件校验安装。

供 setup.ps1 在“新机没有仓库、也没有 Python”时下载到临时目录后调用：

    python remote_sync.py install --dest D:\path\to\technical-analysis-stock-selection

只使用 Python 标准库；只读公开仓库时不需要任何令牌。若设置了 GITEE_TOKEN，
或设置了指向私密令牌文件的 TAS_BOOTSTRAP_GITEE_TOKEN_FILE（setup.ps1 的
-GiteeTokenFile 会仅在子进程环境传入该路径），则用 Authorization: Bearer
提高额度；令牌绝不打印、绝不拼进 URL、绝不写入目标仓库。

安装语义：
- 取 Gitee 分支最新 commit 的 recursive tree（truncated 直接拒绝）；
- 下载该 commit 的全部 Git 跟踪 blob，逐文件核对 Git blob SHA-1 与大小；
- 再按发布清单 versioning/current.json 的 manifest 逐文件核对 SHA-256 与大小；
- 目标目录非空且不是本工具安装副本时拒绝覆盖（保护现有开发工作区）；
- 更新已有安装副本时，只允许覆盖“仍是上次安装内容”或“已等于远端内容”的文件，
  发现本地手工修改则拒绝（--force 才覆盖），并用 .tas_install.json 记录安装身份。

这是只读使用副本的安装通道；需要提交/发布时仍使用 Git clone + publish_gitee。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

OWNER = "rising-of-the-dragon"
REPO = "technical-analysis"
DEFAULT_BRANCH = "master"
API = f"https://gitee.com/api/v5/repos/{OWNER}/{REPO}"
RAW = f"https://gitee.com/{OWNER}/{REPO}/raw"
STATE_NAME = ".tas_install.json"
RETRYABLE = {429, 451, 500, 502, 503, 504}


class SyncError(RuntimeError):
    pass


def git_blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def _safe_rel(path: str) -> str:
    if not isinstance(path, str) or not path or "\\" in path or path.startswith("/"):
        raise SyncError(f"非法远端路径：{path!r}")
    pure = PurePosixPath(path)
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise SyncError(f"非法远端路径：{path!r}")
    return pure.as_posix()


def _read_bootstrap_token() -> str:
    """只读安装可选令牌；来源仅进程环境，不读取/打印仓库凭据。"""
    env_token = (os.environ.get("GITEE_TOKEN") or "").strip()
    if env_token:
        return env_token
    path_text = (os.environ.get("TAS_BOOTSTRAP_GITEE_TOKEN_FILE") or "").strip()
    if not path_text:
        return ""
    try:
        raw = Path(path_text).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise SyncError(f"安装用令牌文件不可读：{type(exc).__name__}（不打印内容）") from exc
    match = re.search(r"https://([^:]+):([^@]+)@gitee\.com", raw)
    if match:
        return match.group(2)
    match = re.match(r"^([^:\s]+):(\S+)$", raw)
    if match:
        return match.group(2)
    if raw and not re.search(r"\s", raw):
        return raw
    raise SyncError("安装用令牌文件格式无法识别（不打印内容）")


def _http(url: str, token: str = "", *, raw: bool = False, timeout: int = 45, retries: int = 6):
    headers = {
        "User-Agent": "TAS-RemoteSync/1.0",
        "Cache-Control": "no-cache",
        "Accept": "application/octet-stream" if raw else "application/json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    last: Exception | None = None
    for attempt in range(retries):
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = response.read()
                if raw:
                    return data
                return json.loads(data.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (401, 403):
                mode = "已认证" if token else "匿名"
                raise SyncError(
                    f"Gitee HTTP {exc.code}（{mode}）：令牌无效/权限不足或匿名额度限流；不输出令牌"
                ) from exc
            if exc.code in RETRYABLE and attempt < retries - 1:
                time.sleep(min(12.0, 0.6 * (2**attempt)) + random.random() * 0.3)
                continue
            raise SyncError(f"Gitee HTTP {exc.code}：{url.split('?')[0]}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last = exc
            if attempt < retries - 1:
                time.sleep(min(8.0, 0.5 * (2**attempt)) + random.random() * 0.2)
                continue
            raise SyncError(f"Gitee 网络失败（{type(exc).__name__}）：{url.split('?')[0]}") from exc
    raise SyncError(f"Gitee 请求重试耗尽：{type(last).__name__ if last else 'unknown'}")


def snapshot(branch: str, token: str) -> dict[str, Any]:
    info = _http(f"{API}/branches/{urllib.parse.quote(branch)}", token)
    sha = str((info.get("commit") or {}).get("sha") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise SyncError("远端分支没有合法 commit sha")
    payload = _http(f"{API}/git/trees/{sha}?recursive=1", token)
    if payload.get("truncated"):
        raise SyncError("Gitee tree 被截断，拒绝在残缺清单上安装")
    tree: dict[str, dict[str, Any]] = {}
    for item in payload.get("tree") or []:
        if item.get("type") != "blob":
            continue
        path = _safe_rel(str(item.get("path") or ""))
        tree[path] = {"sha": str(item.get("sha") or ""), "size": int(item.get("size") or 0)}
    if not tree:
        raise SyncError("远端 tree 为空")
    if not all(re.fullmatch(r"[0-9a-f]{40}", meta["sha"]) for meta in tree.values()):
        raise SyncError("远端 tree 含非法 blob sha")
    return {"sha": sha, "branch": branch, "tree": tree}


def _atomic_write(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".tas-install-{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, dest)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _read_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SyncError(f"安装状态文件损坏：{path.name}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise SyncError("安装状态文件 schema 非法")
    return data


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_release(dest: Path) -> int:
    """对整棵已安装树的发布清单逐文件校验 SHA-256 与大小。"""
    try:
        current = json.loads((dest / "versioning/current.json").read_text(encoding="utf-8"))
        manifest_path = dest / str(current.get("current_path") or "") / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError) as exc:
        raise SyncError("安装后缺少可读的发布清单（versioning/current.json）") from exc
    files = manifest.get("files") or {}
    if not isinstance(files, dict) or not files:
        raise SyncError("发布清单 files 为空")
    for rel, meta in files.items():
        safe = _safe_rel(str(rel))
        path = dest / safe
        if not path.is_file():
            raise SyncError(f"发布文件缺失：{safe}")
        if path.stat().st_size != int(meta.get("size", -1)):
            raise SyncError(f"发布文件大小不符：{safe}")
        if _sha256_file(path) != meta.get("sha256"):
            raise SyncError(f"发布文件 SHA-256 不符：{safe}")
    return len(files)


def install(
    dest: Path | str,
    *,
    branch: str = DEFAULT_BRANCH,
    workers: int = 8,
    force: bool = False,
) -> dict[str, Any]:
    dest = Path(dest).expanduser().resolve()
    state_path = dest / STATE_NAME
    token = _read_bootstrap_token()
    remote = snapshot(branch, token)
    tree = remote["tree"]
    previous = _read_state(state_path)
    prev_files = {str(k): str(v) for k, v in (previous.get("files") or {}).items()}
    if dest.exists():
        existing = [p for p in dest.iterdir() if p.name != STATE_NAME]
        if existing and not previous and not force:
            raise SyncError("目标目录非空且不是 remote_sync 安装副本；拒绝覆盖现有工作区（--force 才覆盖）")
    # 更新已有安装副本：保护本地手工修改。
    if previous and not force:
        conflicts: list[str] = []
        for rel, meta in tree.items():
            target = dest / rel
            if not target.is_file():
                continue
            local_sha = git_blob_sha(target.read_bytes())
            if local_sha != meta["sha"] and local_sha != prev_files.get(rel):
                conflicts.append(rel)
        for rel in prev_files:
            if rel in tree:
                continue
            target = dest / rel
            if target.is_file() and git_blob_sha(target.read_bytes()) != prev_files[rel]:
                conflicts.append(rel)
        if conflicts:
            raise SyncError("发现本地修改，拒绝覆盖：" + ", ".join(conflicts[:8]) + "（--force 才覆盖）")
    dest.mkdir(parents=True, exist_ok=True)
    # 先写“安装中”的状态：若下载中断，重试会被识别为本工具的半成品安装，
    # 只接受“仍等于上次安装内容”或“已等于本次远端内容”的文件，不覆盖本地修改。
    if not previous or previous.get("sha") != remote["sha"] or previous.get("status") != "installed":
        provisional = {
            "schema": 1,
            "tool": "remote_sync.py",
            "owner": OWNER,
            "repo": REPO,
            "branch": remote["branch"],
            "sha": remote["sha"],
            "status": "installing",
            "files": prev_files,
        }
        _atomic_write(state_path, (json.dumps(provisional, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    todo: list[str] = []
    for rel, meta in sorted(tree.items()):
        target = dest / rel
        if target.is_file() and target.stat().st_size == meta["size"] and git_blob_sha(target.read_bytes()) == meta["sha"]:
            continue
        todo.append(rel)
    print(f"[remote_sync] 远端 {remote['sha'][:12]}；文件 {len(tree)} 个；需下载/更新 {len(todo)} 个", flush=True)
    lock = threading.Lock()
    done = {"count": 0}

    def fetch(rel: str) -> tuple[str, bytes]:
        url = f"{RAW}/{remote['sha']}/{urllib.parse.quote(rel)}"
        data = _http(url, token, raw=True)
        expected = tree[rel]
        if len(data) != expected["size"] or git_blob_sha(data) != expected["sha"]:
            raise SyncError(f"下载内容校验失败：{rel}")
        _atomic_write(dest / rel, data)
        with lock:
            done["count"] += 1
            if done["count"] % 100 == 0 or done["count"] == len(todo):
                print(f"[remote_sync] 校验写入 {done['count']}/{len(todo)}", flush=True)
        return rel, data

    if todo:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(int(workers), 16))) as pool:
            futures = [pool.submit(fetch, rel) for rel in todo]
            try:
                for fut in concurrent.futures.as_completed(futures):
                    fut.result()
            except Exception:
                for fut in futures:
                    fut.cancel()
                raise
    # 更新时清理“仍为上次安装内容”的远端已删除文件；本地修改文件不动。
    removed = 0
    for rel in sorted(set(prev_files) - set(tree)):
        target = dest / rel
        if not target.is_file():
            continue
        if git_blob_sha(target.read_bytes()) == prev_files[rel] or force:
            target.unlink()
            removed += 1
    verified = verify_release(dest)
    version = ""
    try:
        version = (dest / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    state = {
        "schema": 1,
        "tool": "remote_sync.py",
        "owner": OWNER,
        "repo": REPO,
        "branch": remote["branch"],
        "sha": remote["sha"],
        "version": version,
        "status": "installed",
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "files": {rel: meta["sha"] for rel, meta in sorted(tree.items())},
        "release_files_verified": verified,
    }
    _atomic_write(state_path, (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(
        f"[remote_sync] 安装完成：{len(tree)}/{len(tree)} 个文件逐文件校验；"
        f"发布清单 {verified} 个 SHA-256 一致；远端 v{version} @ {remote['sha'][:12]}",
        flush=True,
    )
    if os.environ.get("TAS_SETUP_ORCHESTRATED") != "1":
        reminder = dest / "scripts" / "setup_reminder.py"
        if reminder.is_file():
            try:
                subprocess.run([sys.executable, str(reminder), "--repo", str(dest)], cwd=str(dest), check=False)
            except OSError:
                pass
    return state


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="remote_sync", description="TAS 零 Git、逐文件校验的 Gitee 安装通道")
    sub = parser.add_subparsers(dest="action", required=True)
    install_parser = sub.add_parser("install", help="从 Gitee 安装/更新只读使用副本")
    install_parser.add_argument("--dest", required=True)
    install_parser.add_argument("--branch", default=DEFAULT_BRANCH)
    install_parser.add_argument("--workers", type=int, default=8)
    install_parser.add_argument("--force", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.action == "install":
            install(args.dest, branch=args.branch, workers=args.workers, force=args.force)
        return 0
    except SyncError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("[中断] 安装未完成；已校验文件可安全重试", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
