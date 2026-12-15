#!/usr/bin/env python3
"""TAS 本地残留清理：配置驱动、只清未跟踪的过期/可再生运行产物。

用法::

    python scripts/cleanup.py            # 只读列出将清理的项目，不删除
    python scripts/cleanup.py --apply    # 真正清理
    python scripts/cleanup.py --json     # 机器可读清单

保护规则：
  - 永不删除 Git 跟踪文件、.git、符号链接/目录联接的目标；
  - 保留策略白名单里的有效缓存、可复现证据、最新一次 realtime 结果；
  - 普通 reports/ 运行产物只在整项都超过保留期（默认 24 小时）后才清，
    避免删掉正在查看或刚生成的新结果；
  - 无法核验 Git 跟踪清单时失败关闭：不删任何东西；
  - 删除失败返回非零并列出明细，不把部分失败说成完成。

自动触发：analyze.py、scripts/realtime_scan.py、scripts/cloud_select.py、
scripts/tdx_local_scan.py、scripts/tdx_financial_screen_all.py、
scripts/auto_release.py（实际发车）、scripts/publish_gitee.py（实际发布）
的 CLI 成功结束后调用 post_task_cleanup；清理异常只写 stderr，绝不改变主任务退出码。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

sys.dont_write_bytecode = True
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = Path(__file__).resolve().parent / "cleanup_policy.json"

if __name__ == "__main__":
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(ROOT)


class CleanupError(RuntimeError):
    """清理策略/安全校验失败（失败关闭，不做删除）。"""


@dataclass(frozen=True)
class Item:
    path: Path
    reason: str
    size: int
    is_dir: bool


def _positive_float(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise CleanupError(f"{name} 必须是数字") from exc
    if not math.isfinite(number) or number < 0:
        raise CleanupError(f"{name} 必须是非负有限数字")
    return number


def _plain_names(value: Any, name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise CleanupError(f"{name} 必须是非空字符串数组")
    for x in value:
        if "/" in x or "\\" in x or x in {".", ".."}:
            raise CleanupError(f"{name} 不能包含路径分隔符：{x!r}")
    return list(value)


def _safe_globs(value: Any, name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise CleanupError(f"{name} 必须是 glob 字符串数组")
    for pattern in value:
        if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
            raise CleanupError(f"{name} 不允许绝对路径或 ..：{pattern!r}")
    return list(value)


def load_policy(path: Path | str | None = None) -> dict[str, Any]:
    """读取并校验清理策略 JSON；缺失/非法时抛 CleanupError。"""
    policy_path = Path(path) if path is not None else POLICY_PATH
    try:
        raw = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CleanupError(f"读取清理策略失败：{policy_path}: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("schema") != 1:
        raise CleanupError("清理策略 schema 必须为 1")
    policy: dict[str, Any] = {}
    policy["grace_hours"] = _positive_float(raw.get("grace_hours", 24), "grace_hours")
    policy["workspace_generated_grace_hours"] = _positive_float(
        raw.get("workspace_generated_grace_hours", policy["grace_hours"]),
        "workspace_generated_grace_hours",
    )
    for key in ("protected_reports", "realtime_keep", "runtime_dir_names", "runtime_file_suffixes"):
        policy[key] = _plain_names(raw.get(key, []), key)
    for key in ("root_old_file_globs", "versioning_old_globs", "workspace_generated_prefixes"):
        policy[key] = _safe_globs(raw.get(key, []), key)
    return policy


def _is_link(path: Path) -> bool:
    """符号链接或 Windows 目录联接都视为链接，不跟随、不删除指向物。"""
    try:
        if path.is_symlink():
            return True
        checker = getattr(os.path, "isjunction", None)
        return bool(checker and checker(path))
    except OSError:
        return True


def _import_workspace_deps() -> None:
    """本工作区的 dulwich 在仓库外的共享 _deps 中；仅本机缺少 Git CLI 时需要。"""
    deps = ROOT.parent / "_deps"
    if deps.is_dir() and str(deps) not in sys.path:
        sys.path.insert(0, str(deps))


def tracked_paths(root: Path) -> set[str]:
    """返回 HEAD 树 + 索引中的跟踪路径（小写、/ 分隔）。无法核验则抛 CleanupError。"""
    tracked: set[str] = set()
    errors: list[str] = []
    state_file = root / ".tas_install.json"
    if state_file.is_file():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            installed_files = state.get("files") if isinstance(state, dict) else None
            if isinstance(installed_files, dict) and installed_files:
                tracked.update(Path(str(p)).as_posix().casefold() for p in installed_files)
                tracked.add(".tas_install.json")
                return tracked
        except (OSError, json.JSONDecodeError):
            errors.append("install state unreadable")
    try:
        _import_workspace_deps()
        from dulwich.repo import Repo as DulwichRepo

        repo = DulwichRepo(str(root))
        try:
            try:
                index = repo.open_index()
                for path, _entry in index.iteritems():
                    tracked.add(path.decode("utf-8").replace("\\", "/").casefold())
            except Exception as exc:  # noqa: BLE001
                errors.append(f"index: {type(exc).__name__}: {exc}")
            try:
                commit = repo[repo.head()]

                def walk(tree: Any, prefix: str = "") -> Iterable[str]:
                    for entry in tree.iteritems():
                        rel = prefix + entry.path.decode("utf-8")
                        if entry.mode == 0o040000:
                            yield from walk(repo[entry.sha], rel + "/")
                        else:
                            yield rel

                tracked.update(p.replace("\\", "/").casefold() for p in walk(repo[commit.tree]))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"HEAD: {type(exc).__name__}: {exc}")
        finally:
            repo.close()
        if tracked:
            return tracked
    except Exception as exc:  # noqa: BLE001
        errors.append(f"dulwich: {type(exc).__name__}: {exc}")

    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0:
            return {
                p.decode("utf-8").replace("\\", "/").casefold()
                for p in proc.stdout.split(b"\0")
                if p
            }
        errors.append(f"git ls-files: rc={proc.returncode}")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"git ls-files: {type(exc).__name__}: {exc}")
    raise CleanupError("无法核验 Git 跟踪清单，拒绝清理：" + "；".join(errors))


def _rel(path: Path, root: Path) -> str:
    try:
        return Path(os.path.relpath(path, root)).as_posix()
    except ValueError:
        return path.as_posix()


def _realtime_keep_for_current_scan(realtime: Path, base: Iterable[str]) -> set[str]:
    """固定结果文件 + 与当前 realtime_scan.json 的 as_of 日期匹配的 HTML 是当前结果。"""
    keep = set(base)
    try:
        payload = json.loads((realtime / "realtime_scan.json").read_text(encoding="utf-8"))
        as_of = str(payload.get("as_of") or "").strip()
    except (OSError, json.JSONDecodeError, TypeError):
        as_of = ""
    if len(as_of) == 8 and as_of.isdigit():
        iso = f"{as_of[:4]}-{as_of[4:6]}-{as_of[6:8]}"
        for item in realtime.glob(f"*{iso}*.html"):
            if item.is_file():
                keep.add(item.name)
    return keep


def _tracked_conflict(path: Path, root: Path, tracked: set[str]) -> bool:
    try:
        rel = path.relative_to(root).as_posix().casefold()
    except ValueError:
        return False  # 工作区父目录里的 TAS 测试临时目录不在 Git 树内
    if not rel or rel == ".git" or rel.startswith(".git/"):
        return True
    prefix = rel.rstrip("/") + "/"
    return any(t == rel or t.startswith(prefix) for t in tracked)


def _tree_size(path: Path) -> int:
    total = 0
    if not path.is_dir():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    for item in path.rglob("*"):
        try:
            if item.is_file() and not _is_link(item):
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _old_tree_info(path: Path, cutoff: float) -> tuple[int, bool] | None:
    """目录/文件全部为普通旧文件时返回 (bytes, True)；含链接、新文件或读取失败返回 None/False。"""
    try:
        if _is_link(path):
            return None
        if path.is_file():
            st = path.stat()
            return st.st_size, st.st_mtime <= cutoff
        if not path.is_dir():
            return None
        total = 0
        newest = 0.0
        stack = [path]
        while stack:
            current = stack.pop()
            st = current.lstat()
            if _is_link(current) or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                return None
            newest = max(newest, st.st_mtime)
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
            else:
                stack.extend(current.iterdir())
        if newest == 0.0:
            newest = path.lstat().st_mtime
        return total, newest <= cutoff
    except OSError:
        return None


def _collect_plan(
    root: Path,
    policy: dict[str, Any],
    tracked: set[str],
    *,
    now: float | None = None,
    include_workspace: bool = True,
) -> list[Item]:
    root = root.resolve()
    current = time.time() if now is None else float(now)
    cutoff = current - policy["grace_hours"] * 3600.0
    ws_cutoff = current - policy["workspace_generated_grace_hours"] * 3600.0
    planned: dict[Path, Item] = {}
    protected = set(policy["protected_reports"])
    realtime_keep = set(policy["realtime_keep"])
    runtime_names = set(policy["runtime_dir_names"])
    runtime_suffixes = tuple(policy["runtime_file_suffixes"])

    def add(path: Path, reason: str, size: int, is_dir: bool) -> None:
        try:
            path.relative_to(root)
        except ValueError:
            pass  # 允许仓库父目录下的 TAS 测试临时目录
        if _is_link(path) or _tracked_conflict(path, root, tracked):
            return
        if any(existing == path for existing in planned):
            return
        planned[path] = Item(path, reason, size, is_dir)

    reports = root / "reports"
    if reports.is_dir() and not _is_link(reports):
        for child in sorted(reports.iterdir(), key=lambda p: p.name.casefold()):
            if _is_link(child):
                continue
            if child.name == "realtime" and child.is_dir():
                keep_for_realtime = _realtime_keep_for_current_scan(child, realtime_keep)
                for entry in sorted(child.iterdir(), key=lambda p: p.name.casefold()):
                    if entry.name in keep_for_realtime or _is_link(entry):
                        continue
                    info = _old_tree_info(entry, cutoff)
                    if info is not None and info[1]:
                        add(entry, "reports/realtime 已过期运行产物", info[0], entry.is_dir())
                continue
            if child.name in protected:
                continue
            info = _old_tree_info(child, cutoff)
            if info is not None and info[1]:
                add(child, "reports 中不在保护白名单且已过期的运行产物", info[0], child.is_dir())

    # 可再生的字节码 / 测试临时目录：立即清理；跳过 .git 与链接。
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        if current_dir == root / ".git":
            dirnames[:] = []
            continue
        for name in list(dirnames):
            candidate_dir = current_dir / name
            if name == ".git" or _is_link(candidate_dir):
                dirnames.remove(name)
                continue
            if name in runtime_names or name.startswith("pytest-cache-files-"):
                add(candidate_dir, "可再生字节码/测试临时目录", _tree_size(candidate_dir), True)
                dirnames.remove(name)
        for name in filenames:
            if name.endswith(runtime_suffixes):
                candidate_file = current_dir / name
                if not _is_link(candidate_file):
                    add(candidate_file, "可再生字节码文件", _tree_size(candidate_file), False)

    # 仓库根目录的过期诊断日志。
    for pattern in policy["root_old_file_globs"]:
        for candidate_file in root.glob(pattern):
            if candidate_file.is_file():
                info = _old_tree_info(candidate_file, cutoff)
                if info is not None and info[1]:
                    add(candidate_file, "仓库根目录过期日志", info[0], False)

    # versioning 中不承载当前运行态的历史 sidecar / 未完成临时物。
    versioning = root / "versioning"
    if versioning.is_dir() and not _is_link(versioning):
        for pattern in policy["versioning_old_globs"]:
            for candidate in versioning.glob(pattern):
                info = _old_tree_info(candidate, cutoff)
                if info is not None and info[1]:
                    add(candidate, "versioning 已过期可再生产物", info[0], candidate.is_dir())

    # TAS 测试遗留的目录前缀：只在仓库与仓库父目录的一级子项中查找，且需整体过期。
    if include_workspace:
        seen_roots: set[Path] = set()
        for base in (root, root.parent):
            if base in seen_roots or not base.is_dir():
                continue
            seen_roots.add(base)
            for prefix in policy["workspace_generated_prefixes"]:
                for candidate in base.glob(prefix + "*"):
                    info = _old_tree_info(candidate, ws_cutoff)
                    if info is not None and info[1]:
                        add(candidate, "TAS 测试遗留的过期临时物", info[0], candidate.is_dir())

    return sorted(planned.values(), key=lambda item: _rel(item.path, root).casefold())


def _remove(item: Item) -> None:
    path = item.path
    if not (path.exists() or path.is_symlink()):
        return
    if path.is_symlink():
        path.unlink()
        return
    if path.is_dir():
        def onerror(func: Any, target: str, _exc: Any) -> None:  # noqa: ANN401
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            func(target)

        shutil.rmtree(path, onerror=onerror)
    else:
        try:
            path.unlink()
        except PermissionError:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            path.unlink()


def run_cleanup(
    root: Path | str | None = None,
    *,
    policy_path: Path | str | None = None,
    apply: bool = False,
    grace_hours: float | None = None,
    quiet: bool = False,
    json_output: bool = False,
    now: float | None = None,
    include_workspace: bool = True,
) -> int:
    """执行清理或只读计划；返回 0 成功/无残留，1 删除失败，2 策略或安全校验失败。"""
    try:
        repo = Path(root).resolve() if root is not None else ROOT
        policy = load_policy(policy_path)
        if grace_hours is not None:
            override = _positive_float(grace_hours, "grace_hours")
            policy["grace_hours"] = override
            policy["workspace_generated_grace_hours"] = override
        if not repo.is_dir():
            raise CleanupError(f"仓库目录不存在：{repo}")
        tracked = tracked_paths(repo)
        items = _collect_plan(repo, policy, tracked, now=now, include_workspace=include_workspace)
    except CleanupError as exc:
        print(f"[清理失败] {exc}", file=sys.stderr)
        return 2
    total = sum(item.size for item in items)
    failures: list[dict[str, str]] = []
    removed = 0
    if apply:
        for item in items:
            try:
                _remove(item)
                removed += 1
            except Exception as exc:  # noqa: BLE001
                failures.append({"path": _rel(item.path, repo), "error": f"{type(exc).__name__}: {exc}"})
    payload = {
        "root": str(repo),
        "applied": bool(apply),
        "count": len(items),
        "bytes": total,
        "items": [
            {"path": _rel(item.path, repo), "kind": "dir" if item.is_dir else "file", "size": item.size, "reason": item.reason}
            for item in items
        ],
        "removed": removed,
        "failures": failures,
    }
    if json_output:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not quiet:
        print(f"TAS 本地残留：{len(items)} 项，约 {total / 1048576:.2f} MB")
        for item in items:
            print(f"  {'DIR ' if item.is_dir else 'FILE'} {item.size:>10}  {_rel(item.path, repo)}  [{item.reason}]")
        if not apply:
            print("只读检查，未删除。确认后运行：python scripts/cleanup.py --apply")
        else:
            print(f"已删除 {removed} 项；失败 {len(failures)} 项")
    if failures:
        for failure in failures:
            print(f"  [失败] {failure['path']}: {failure['error']}", file=sys.stderr)
        return 1
    return 0


def post_task_cleanup(root: Path | str | None = None) -> None:
    """TAS CLI 成功收尾时的尽力清理：永不抛出、不改变主任务退出码。"""
    try:
        run_cleanup(root, apply=True, quiet=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[清理警告] {type(exc).__name__}: {exc}", file=sys.stderr)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tas_cleanup", description="TAS 本地残留清理（默认只读）")
    parser.add_argument("--root", default=str(ROOT), help="仓库根（默认本脚本上级目录）")
    parser.add_argument("--policy", default=None, help="替代的清理策略 JSON")
    parser.add_argument("--apply", action="store_true", help="真正删除；默认只读列出")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--quiet", action="store_true", help="不打印常规摘要，错误仍输出到 stderr")
    parser.add_argument("--grace-hours", type=float, default=None, help="覆盖过期保留小时数（默认用策略）")
    parser.add_argument("--no-workspace", action="store_true", help="不扫描仓库父目录下的 TAS 测试遗留")
    args = parser.parse_args(list(argv) if argv is not None else None)
    return run_cleanup(
        root=args.root,
        policy_path=args.policy,
        apply=args.apply,
        grace_hours=args.grace_hours,
        quiet=args.quiet,
        json_output=args.json,
        include_workspace=not args.no_workspace,
    )


if __name__ == "__main__":
    raise SystemExit(main())
