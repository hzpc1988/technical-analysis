#!/usr/bin/env python3
"""publish_gitee.py —— 把本地版本发布到 Gitee，并做**发布一致性校验**。

设计（对应“本地与云端要不要完全一致”的结论）：

- **不需要**本地工作区与云端逐字节一致（本地有报告、缓存、凭据、未发布改动）；
- **需要**两件强一致：
  1. **git 树一致**：云端 HEAD commit == 本地 HEAD commit（原子推送、可追溯）；
  2. **发布快照一致**：发布清单里的每个文件，在云端对应路径上内容相同（git blob 校验）。
- 推送只用 **git 原子 push**（dulwich，无需系统 git），不做 Gitee 逐文件 API 上传
  （那会重演 iia/analysis-engine 的“半发布”问题）。
- 推完**回读校验**：Gitee API 取分支/标签/tree，逐文件比对；全过才写 `verified` 状态。
- 状态写入 `versioning/publish_state.json` 与 `publish_history.jsonl`（运行态，不入库）；
  失败/不一致走与自动发车相同的告警通道（告警文件 + console + 可选 webhook）。

用法::

    python scripts/publish_gitee.py --dry-run        # 只算计划，不推
    python scripts/publish_gitee.py                  # 推送 + 校验
    python scripts/publish_gitee.py --force          # 首次发布/远端历史不一致时覆盖分支
    python scripts/publish_gitee.py --verify-only    # 只校验远端，不推送
    python scripts/publish_gitee.py --json

凭据：优先 `GITEE_TOKEN` + `GITEE_USER` 环境变量；否则读 `versioning.json.publish.gitee.credential_file`
（一行 `https://user:token@gitee.com`）。**任何输出都不打印 token。**
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.auto_release import build_event, notify, prepare_env  # noqa: E402
from scripts.versionctl import Versioning, VersioningError, now_iso, read_json, write_json_atomic  # noqa: E402

STATE_DIR = "versioning"
PUBLISH_STATE = f"{STATE_DIR}/publish_state.json"
PUBLISH_HISTORY = f"{STATE_DIR}/publish_history.jsonl"


class PublishError(Exception):
    """发布失败（中文原因，CLI 退出码 1）。"""


# ---------------------------------------------------------------------------
# 凭据与远程配置
# ---------------------------------------------------------------------------
def parse_credential_text(text: str) -> Tuple[str, str]:
    """解析 `https://user:token@gitee.com`（或 `user:token`）为 (user, token)。"""
    text = (text or "").strip()
    match = re.search(r"https://([^:]+):([^@]+)@gitee\.com", text)
    if match:
        return match.group(1), match.group(2)
    match = re.match(r"^([^:\s]+):(\S+)$", text)
    if match:
        return match.group(1), match.group(2)
    raise PublishError("凭据格式无法识别：期望 `https://user:token@gitee.com` 或 `user:token`（不打印内容）")


def load_credentials(config: Dict[str, Any], root: Path) -> Tuple[str, str, str]:
    """返回 (username, token, source)。环境变量优先；不打印任何秘密。"""
    user = (os.environ.get("GITEE_USER") or "").strip()
    token = (os.environ.get("GITEE_TOKEN") or "").strip()
    if token:
        if not user:
            raise PublishError("已设置 GITEE_TOKEN，但缺少 GITEE_USER（Gitee 推送需要用户名）")
        return user, token, "env"
    credential_file = (config.get("credential_file") or "").strip()
    if not credential_file:
        raise PublishError("没有凭据：请设置 GITEE_TOKEN/GITEE_USER，或在 versioning.json.publish.gitee.credential_file 指定")
    path = Path(credential_file)
    if not path.is_absolute():
        path = (root / path).resolve()
    if not path.exists():
        raise PublishError(f"凭据文件不存在：{path}")
    user, token = parse_credential_text(path.read_text(encoding="utf-8"))
    return user, token, f"file:{path.name}"


def gitee_config(v: Versioning) -> Dict[str, Any]:
    cfg = ((v.policy.get("publish") or {}).get("gitee") or {})
    if not cfg.get("remote"):
        raise PublishError("versioning.json.publish.gitee.remote 未配置")
    return cfg


# ---------------------------------------------------------------------------
# Gitee API（只读校验用）
# ---------------------------------------------------------------------------
class GiteeApi:
    def __init__(self, token: str, api_base: str = "https://gitee.com/api/v5", owner: str = "", repo: str = "") -> None:
        self.token = token
        self.api_base = api_base.rstrip("/")
        self.owner = owner
        self.repo = repo

    def _get(self, path: str) -> Any:
        url = f"{self.api_base}/repos/{self.owner}/{self.repo}/{path}"
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}access_token={urllib.parse.quote(self.token)}"
        request = urllib.request.Request(url, headers={"User-Agent": "TAS-Publish/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise PublishError(f"Gitee API {path} 返回 HTTP {exc.code}") from exc

    def branch_sha(self, branch: str) -> str:
        return str(self._get(f"branches/{branch}").get("commit", {}).get("sha", ""))

    def tags(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        page = 1
        while True:
            items = self._get(f"tags?per_page=100&page={page}") or []
            if not items:
                break
            for item in items:
                commit = item.get("commit") or {}
                out[str(item.get("name"))] = str(commit.get("sha", ""))
            if len(items) < 100:
                break
            page += 1
        return out

    def tree(self, sha: str) -> Dict[str, Dict[str, Any]]:
        data = self._get(f"git/trees/{sha}?recursive=1")
        return {str(item["path"]): item for item in (data.get("tree") or []) if item.get("type") == "blob"}


# ---------------------------------------------------------------------------
# 本地 git（dulwich）与文件哈希
# ---------------------------------------------------------------------------
def dulwich_repo(root: Path):
    try:
        from dulwich.repo import Repo
    except Exception as exc:  # noqa: BLE001
        raise PublishError("缺少 dulwich（纯 Python git）。安装：pip install dulwich；无系统 git 也能用") from exc
    if not (root / ".git").exists():
        raise PublishError(f"{root} 不是 git 仓库（缺 .git）")
    return Repo(str(root))


def local_git_blob_sha1(path: Path) -> str:
    """计算 git blob sha1（与 Gitee tree 的 sha 字段同口径）。"""
    data = path.read_bytes()
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def _peel_tag_to_commit(repo, sha: bytes) -> str:
    """把 tag ref 指向的对象（可能是 annotated tag）剥到 commit sha。"""
    from dulwich.objects import Tag

    current = sha
    seen = set()
    while current not in seen:
        seen.add(current)
        obj = repo.get_object(current)
        if isinstance(obj, Tag):
            current = obj.object[1]
            continue
        return current.decode() if isinstance(current, bytes) else str(current)
    return current.decode() if isinstance(current, bytes) else str(current)


def local_head_info(root: Path) -> Dict[str, Any]:
    from dulwich.repo import Repo

    repo = Repo(str(root))
    try:
        head = repo.head().decode()
        refs = repo.get_refs()
        branch = ""
        for key in refs:
            if key.startswith(b"refs/heads/"):
                branch = key.decode().replace("refs/heads/", "")
                break
        # 注意：annotated tag 的 ref 指向 tag 对象，这里统一剥到 commit，便于与 Gitee API 的 commit sha 比较
        tags = {
            key.decode().replace("refs/tags/", ""): _peel_tag_to_commit(repo, ref)
            for key, ref in refs.items()
            if key.startswith(b"refs/tags/")
        }
        return {"head": head, "branch": branch, "tags": tags}
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 一致性校验
# ---------------------------------------------------------------------------
def compare_release_snapshot(manifest: Dict[str, Any], root: Path, remote_tree: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """比对发布清单（sha256）与远端 tree（git blob sha1）。

    返回 {ok, checked, missing, mismatched, extra_in_manifest}。
    """
    files = manifest.get("files") or {}
    missing: List[str] = []
    mismatched: List[str] = []
    for rel_path, info in files.items():
        local = root / rel_path
        remote = remote_tree.get(rel_path)
        if remote is None:
            missing.append(rel_path)
            continue
        if not local.exists():
            missing.append(rel_path)
            continue
        if local_git_blob_sha1(local) != remote.get("sha"):
            mismatched.append(rel_path)
    return {
        "ok": not missing and not mismatched,
        "checked": len(files),
        "missing": missing[:20],
        "mismatched": mismatched[:20],
        "missing_count": len(missing),
        "mismatched_count": len(mismatched),
    }


# ---------------------------------------------------------------------------
# 推送与状态
# ---------------------------------------------------------------------------
def push_git(root: Path, remote: str, branch: str, tags: Sequence[str], user: str, token: str, *, force: bool) -> Dict[str, Any]:
    """用 dulwich 原子推送分支（首次/远端历史不一致时 force）与缺失标签。"""
    from dulwich import porcelain

    local = local_head_info(root)
    refspecs = [f"refs/heads/{branch}:refs/heads/{branch}"]
    out, err = None, None
    from io import BytesIO

    out, err = BytesIO(), BytesIO()
    try:
        branch_result = porcelain.push(
            str(root), remote, refspecs=refspecs, force=force, username=user, password=token,
            outstream=out, errstream=err,
        )
    except Exception as exc:  # noqa: BLE001
        raise PublishError(f"git 推送分支失败：{type(exc).__name__}: {str(exc)[:300]}") from exc
    tag_refspecs = [f"refs/tags/{tag}:refs/tags/{tag}" for tag in tags]
    tag_result = None
    tag_error = ""
    if tag_refspecs:
        out2, err2 = BytesIO(), BytesIO()
        try:
            tag_result = porcelain.push(
                str(root), remote, refspecs=tag_refspecs, force=False, username=user, password=token,
                outstream=out2, errstream=err2,
            )
        except Exception as exc:  # noqa: BLE001 - 标签推送失败单独记录（不掩盖分支结果）
            tag_error = f"{type(exc).__name__}: {str(exc)[:300]}"
    return {
        "branch": branch,
        "branch_head": local["head"],
        "branch_result": {key.decode() if isinstance(key, bytes) else str(key): (value.decode() if isinstance(value, bytes) else str(value)) for key, value in (getattr(branch_result, "refs", {}) or {}).items()},
        "tags_pushed": len(tag_refspecs),
        "tag_error": tag_error,
        "stdout_tail": (out.getvalue() + (out2.getvalue() if tag_refspecs else b"")).decode("utf-8", "replace")[-400:],
        "stderr_tail": (err.getvalue() + (err2.getvalue() if tag_refspecs else b"")).decode("utf-8", "replace")[-400:],
    }


def write_publish_state(root: Path, payload: Dict[str, Any]) -> None:
    write_json_atomic(root / PUBLISH_STATE, payload)
    history = root / PUBLISH_HISTORY
    history.parent.mkdir(parents=True, exist_ok=True)
    with open(history, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def publish(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    prepare_env(root)
    try:
        v = Versioning(root)
        cfg = gitee_config(v)
        remote = str(cfg["remote"])
        branch = str(cfg.get("branch", "master"))
        api_base = str((cfg.get("verify") or {}).get("api_base", "https://gitee.com/api/v5"))
        owner = str(cfg.get("owner", ""))
        repo_name = str(cfg.get("repo", ""))
        if not owner or not repo_name:
            match = re.search(r"gitee\.com/([^/]+)/([^/]+?)(?:\.git)?$", remote)
            if not match:
                raise PublishError(f"无法从 remote 解析 owner/repo：{remote}")
            owner, repo_name = match.group(1), match.group(2)
        user, token, cred_source = load_credentials(cfg, root)
    except PublishError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 2

    local = local_head_info(root)
    current = read_json(v.current_path, {}) or {}
    train = current.get("train_id", "")
    if not train:
        print("[失败] 还没有发布列车；先跑 auto_release.py --task-end", file=sys.stderr)
        return 2
    manifest_path = v.releases_dir / train / "manifest.json"
    manifest = read_json(manifest_path)
    if not manifest:
        print(f"[失败] 发布清单不存在：{rel_path(root, manifest_path)}", file=sys.stderr)
        return 2
    # 预检：本地不能有未发布改动 / 待发布片段
    pending_changes = v.pending_changes()
    diffs = v.detect_changes()
    preflight = v.verify()
    if not preflight.get("ok"):
        print("[失败] 本地版本状态不一致，先修复：", file=sys.stderr)
        for item in preflight.get("problems", [])[:10]:
            print(f"  - {item}", file=sys.stderr)
        return 1
    if (pending_changes or diffs) and not args.allow_dirty:
        print(f"[失败] 有未发布改动（片段 {len(pending_changes)}，文件差异 {len(diffs)}）；先跑 auto_release.py --task-end 或加 --allow-dirty", file=sys.stderr)
        return 1

    plan = {
        "remote": remote,
        "branch": branch,
        "local_head": local["head"],
        "train_id": train,
        "skill_version": manifest.get("skill_version"),
        "release_files": len(manifest.get("files") or {}),
        "tags": len(local["tags"]),
        "force": bool(args.force),
        "credential_source": cred_source,
        "verify_only": bool(args.verify_only),
    }
    if args.dry_run:
        print(json.dumps({"ok": True, "dry_run": True, "plan": plan}, ensure_ascii=False, indent=2) if args.json else f"[dry-run] {json.dumps(plan, ensure_ascii=False)}")
        return 0

    push_info: Dict[str, Any] = {}
    if not args.verify_only:
        # 远端标签预检：同名标签必须指向同一提交（tag 不可移动）
        try:
            api = GiteeApi(token, api_base, owner, repo_name)
            remote_tags = api.tags()
        except PublishError as exc:
            print(f"[失败] 读取远端标签失败：{exc}", file=sys.stderr)
            return 1
        drift = [tag for tag, sha in local["tags"].items() if tag in remote_tags and remote_tags[tag] != sha]
        if drift and not args.force:
            print(f"[失败] 远端已存在同名但不同提交的标签（tag 不可移动）：{drift[:5]}；确认后加 --force", file=sys.stderr)
            return 1
        missing_tags = [tag for tag in local["tags"] if tag not in remote_tags]
        try:
            push_info = push_git(root, remote, branch, missing_tags, user, token, force=args.force)
        except PublishError as exc:
            payload = build_event(root, "publish_failure", summary=f"推送 Gitee 失败：{exc}", remote=remote, train_id=train, plan=plan)
            write_publish_state(root, {**payload, "status": "failed", "checked_at": now_iso()})
            notify(v.policy, root, payload)
            print(f"[失败] {exc}", file=sys.stderr)
            return 1

    # 回读校验
    api = GiteeApi(token, api_base, owner, repo_name)
    try:
        remote_head = api.branch_sha(branch)
        remote_tree = api.tree(remote_head)
        remote_tags = api.tags()
        snapshot = compare_release_snapshot(manifest, root, remote_tree)
        required_tags = [f"v{manifest.get('skill_version')}", f"train-{train}"]
        missing_required = [tag for tag in required_tags if tag not in remote_tags]
        required_mismatch = [
            tag for tag in required_tags
            if tag in remote_tags and tag in local["tags"] and remote_tags[tag] != local["tags"][tag]
        ]
        tree_equal = remote_head == local["head"]
        ok = tree_equal and snapshot["ok"] and not missing_required and not required_mismatch
        payload = build_event(
            root,
            "publish_success" if ok else "publish_failure",
            summary=("发布到 Gitee 已校验一致" if ok else "发布到 Gitee 后一致性校验未通过"),
            detail=f"train={train} skill={manifest.get('skill_version')} remote_head={remote_head[:10]} local_head={local['head'][:10]} 文件={snapshot['checked']}",
            remote=remote,
            branch=branch,
            train_id=train,
            skill_version=manifest.get("skill_version"),
            local_head=local["head"],
            remote_head=remote_head,
            tree_equal=tree_equal,
            snapshot=snapshot,
            missing_required_tags=missing_required,
            required_tag_mismatch=required_mismatch,
            tags_checked=len(remote_tags),
            pushed=push_info,
            status="verified" if ok else "mismatch",
            checked_at=now_iso(),
        )
        write_publish_state(root, payload)
        if not ok:
            notify(v.policy, root, payload)
    except PublishError as exc:
        payload = build_event(root, "publish_failure", summary=f"回读校验失败：{exc}", remote=remote, train_id=train, status="unverified", checked_at=now_iso())
        write_publish_state(root, payload)
        notify(v.policy, root, payload)
        print(f"[失败] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    elif ok:
        print(f"[完成] 已发布并校验一致：{remote}")
        print(f"       train={train} skill=v{manifest.get('skill_version')} remote_head={remote_head[:10]}")
        print(f"       发布清单文件 {snapshot['checked']} 个全部一致；标签 {len(remote_tags)} 个")
    else:
        print(f"[失败] 发布后校验未通过：tree_equal={tree_equal} 缺失文件={snapshot['missing_count']} 不一致={snapshot['mismatched_count']} 缺标签={missing_required}")
        return 1
    return 0


def rel_path(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="publish_gitee", description="发布到 Gitee 并做一致性校验")
    parser.add_argument("--root", default=str(ROOT), help="仓库根（默认本脚本上级目录）")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    parser.add_argument("--dry-run", action="store_true", help="只输出计划，不推送")
    parser.add_argument("--verify-only", action="store_true", help="只校验远端，不推送")
    parser.add_argument("--force", action="store_true", help="覆盖远端分支（首次发布/远端历史不同）；允许标签漂移")
    parser.add_argument("--allow-dirty", action="store_true", help="允许有未发布改动（不推荐）")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    args = build_parser().parse_args(argv)
    return publish(args)


if __name__ == "__main__":
    _code = main()
    _argv = set(sys.argv[1:])
    _read_only = bool(_argv & {"--dry-run", "--verify-only"})
    if _code == 0 and not _read_only:
        try:
            from scripts.cleanup import post_task_cleanup
            post_task_cleanup()
        except Exception as _exc:  # noqa: BLE001
            print(f"[清理警告] {type(_exc).__name__}: {_exc}", file=sys.stderr)
    raise SystemExit(_code)
