#!/usr/bin/env python3
"""finalize_task.py —— 任务收尾一条命令：清理、同步文档、发版、推送 Gitee。

流程：清理本地残留 → 刷新自动生成的 ``文件索引.md`` → 自动登记尚未记账的代码改动 →
``auto_release.py --task-end`` 跑全量门禁并提交/打标签 → 提交发布后的 git 元数据 →
``publish_gitee.py`` 推送并回读校验 → 再次清理。任一步失败都返回非零退出码。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence


ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.bootstrap_env import activate_runtime_or_exit

    activate_runtime_or_exit(ROOT)

from scripts import cleanup  # noqa: E402
from scripts.versionctl import Versioning, VersioningError, read_json  # noqa: E402


def _run_script(root: Path, script: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    return subprocess.run(
        [sys.executable, str(root / "scripts" / script), *args],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    decoder = json.JSONDecoder()
    for index, char in enumerate(text or ""):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _tail(proc: subprocess.CompletedProcess[str], limit: int = 500) -> str:
    return ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-limit:]


def record_uncovered_changes(v: Versioning, *, kind: str, scope: str, note: str) -> Dict[str, Any]:
    """为尚未被任何待发布片段覆盖的文件差异自动生成 change 片段。"""
    diffs = v.detect_changes()
    if not diffs:
        return {"recorded": False, "files": [], "diff_count": 0}
    covered: Dict[str, str] = {}
    for change in v.pending_changes():
        for item in change.get("files") or []:
            path = str(item.get("path") or "")
            if path:
                covered[path] = str(item.get("sha256") or "")
    uncovered = [
        str(diff.get("path"))
        for diff in diffs
        if diff.get("path") and covered.get(str(diff.get("path"))) != str(diff.get("sha256") or "")
    ]
    if not uncovered:
        return {"recorded": False, "files": [], "diff_count": len(diffs)}
    result = v.change(kind=kind, note=note, scope=scope, files=uncovered)
    return {
        "recorded": True,
        "id": result.get("id", ""),
        "path": result.get("path", ""),
        "files": uncovered,
        "diff_count": len(diffs),
    }


def commit_release_metadata(root: Path, train_id: str, author: str) -> Dict[str, Any]:
    """发布脚本在创建 commit 后才写 git.json，将其补成一个独立提交保持工作树干净。"""
    from dulwich import porcelain
    from dulwich.repo import Repo

    rel_path = f"versioning/releases/{train_id}/git.json"
    if not (root / rel_path).is_file():
        return {"ok": False, "error": f"发布元数据不存在：{rel_path}"}
    porcelain.add(str(root), paths=[rel_path])
    repo = Repo(str(root))
    try:
        staged = porcelain.status(repo).staged
        if not any(staged.get(key) for key in ("add", "modify", "delete")):
            return {"ok": True, "skipped": True, "path": rel_path}
        ident = author.encode("utf-8")
        message = f"chore: record release {train_id} git metadata".encode("utf-8")
        commit = porcelain.commit(str(root), message=message, author=ident, committer=ident)
        return {"ok": True, "skipped": False, "commit": commit.decode(), "path": rel_path}
    finally:
        repo.close()


def update_remote_tracking_ref(
    root: Path,
    remote_head: str,
    *,
    branch: str = "master",
    remote_name: str = "origin",
) -> Dict[str, Any]:
    """Dulwich 推送不会刷新 refs/remotes，收尾时同步以免 git status 误报领先。"""
    from dulwich.repo import Repo

    if not remote_head or not branch:
        return {"ok": False, "error": "缺少远端分支或提交哈希"}
    ref_name = f"refs/remotes/{remote_name}/{branch}"
    repo = Repo(str(root))
    try:
        key = ref_name.encode("utf-8")
        previous = repo.refs[key].decode("ascii") if key in repo.refs else ""
        if previous == remote_head:
            return {"ok": True, "updated": False, "ref": ref_name, "head": remote_head}
        repo.refs[key] = remote_head.encode("ascii")
        return {"ok": True, "updated": True, "ref": ref_name, "head": remote_head, "previous": previous}
    finally:
        repo.close()


def finalize_task(
    root: Path | str | None = None,
    *,
    kind: str = "fix",
    scope: str = "",
    note: str = "任务收尾自动发布",
    no_push: bool = False,
    skip_index: bool = False,
) -> tuple[int, Dict[str, Any]]:
    """执行完整任务收尾；不清洗任何业务数据，只按仓库 cleanup 策略收尾。"""
    repo_root = Path(root or ROOT).resolve()
    result: Dict[str, Any] = {"ok": False, "root": str(repo_root), "steps": {}}
    cleanup.post_task_cleanup(repo_root)
    result["steps"]["cleanup_initial"] = "done"
    try:
        if not skip_index and (repo_root / "scripts" / "build_file_index.py").is_file():
            index_proc = _run_script(repo_root, "build_file_index.py")
            if index_proc.returncode != 0:
                result["error"] = "文件索引刷新失败：" + _tail(index_proc)
                return 1, result
            result["steps"]["file_index"] = index_proc.stdout.strip()
        try:
            v = Versioning(repo_root)
            recorded = record_uncovered_changes(v, kind=kind, scope=scope, note=note)
        except (VersioningError, OSError, json.JSONDecodeError) as exc:
            result["error"] = f"登记改动失败：{type(exc).__name__}: {exc}"
            return 1, result
        result["recorded"] = recorded

        release_proc = _run_script(
            repo_root, "auto_release.py", "--root", str(repo_root),
            "--task-end", "--note", note, "--json",
        )
        release_json = _extract_json(release_proc.stdout)
        result["auto_release"] = {
            "returncode": release_proc.returncode,
            "action": (release_json or {}).get("action", ""),
            "result": release_json,
            "tail": _tail(release_proc),
        }
        if release_proc.returncode != 0:
            result["error"] = "自动发版失败：" + _tail(release_proc)
            return 1, result

        action = str((release_json or {}).get("action") or "")
        if action == "released":
            train = str(((release_json or {}).get("release") or {}).get("train_id") or "")
            if not train:
                current = read_json(v.current_path, {}) or {}
                train = str(current.get("train_id") or "")
            author = str((v.policy.get("git") or {}).get("author") or "TAS Agent <agent@local>")
            try:
                meta = commit_release_metadata(repo_root, train, author)
            except Exception as exc:  # noqa: BLE001
                result["error"] = f"提交发布元数据失败：{type(exc).__name__}: {exc}"
                return 1, result
            result["metadata_commit"] = meta
            if not meta.get("ok"):
                result["error"] = str(meta.get("error") or "提交发布元数据失败")
                return 1, result

        if not no_push:
            publish_proc = _run_script(repo_root, "publish_gitee.py", "--root", str(repo_root), "--json")
            publish_json = _extract_json(publish_proc.stdout)
            result["publish"] = {
                "returncode": publish_proc.returncode,
                "status": (publish_json or {}).get("status", ""),
                "result": publish_json,
                "tail": _tail(publish_proc),
            }
            if publish_proc.returncode != 0:
                result["error"] = "Gitee 推送或校验失败：" + _tail(publish_proc)
                return 1, result
            remote_head = str((publish_json or {}).get("remote_head") or "")
            branch = str((publish_json or {}).get("branch") or "master")
            try:
                tracking = update_remote_tracking_ref(repo_root, remote_head, branch=branch)
            except Exception as exc:  # noqa: BLE001
                result["error"] = f"刷新 Git 远端跟踪引用失败：{type(exc).__name__}: {exc}"
                return 1, result
            result["remote_tracking"] = tracking
            if not tracking.get("ok"):
                result["error"] = str(tracking.get("error") or "刷新 Git 远端跟踪引用失败")
                return 1, result

        result["ok"] = True
        return 0, result
    finally:
        cleanup.post_task_cleanup(repo_root)
        result["steps"]["cleanup_final"] = "done"


def _print_result(result: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return
    if result.get("ok"):
        recorded = result.get("recorded") or {}
        if recorded.get("recorded"):
            print(f"[登记] 自动登记 {len(recorded.get('files') or [])} 个改动文件：{recorded.get('id')}")
        auto = result.get("auto_release") or {}
        rel = (auto.get("result") or {}).get("release") or {}
        if auto.get("action") == "released":
            print(f"[发版] v{rel.get('skill_version')} · 列车 {rel.get('train_id')} · 门禁通过")
        else:
            print(f"[发版] 跳过：{(auto.get('result') or {}).get('reason') or auto.get('action') or '无需发版'}")
        publish = result.get("publish")
        if publish:
            print(f"[云端] Gitee {publish.get('status') or '已校验'}")
        print("[清理] 完成")
        return
    print(f"[失败] {result.get('error') or '未知错误'}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="finalize_task",
        description="任务收尾一条命令：清理 → 刷新文档 → 自动登记 → 发版提交 → 推送 Gitee → 清理",
    )
    parser.add_argument("--root", default=str(ROOT), help="仓库根目录")
    parser.add_argument("--kind", default="fix", choices=["breaking", "contract", "feat", "fix", "perf", "refactor", "docs", "spec", "test", "chore"])
    parser.add_argument("--scope", default="", help="变更范围")
    parser.add_argument("--note", default="任务收尾自动发布", help="变更说明/发版说明")
    parser.add_argument("--no-push", action="store_true", help="只本地发版，不推送 Gitee")
    parser.add_argument("--skip-index", action="store_true", help="跳过刷新 文件索引.md")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    code, result = finalize_task(
        args.root,
        kind=args.kind,
        scope=args.scope,
        note=args.note,
        no_push=bool(args.no_push),
        skip_index=bool(args.skip_index),
    )
    _print_result(result, bool(args.json))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
