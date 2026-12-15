#!/usr/bin/env python3
"""TAS 新机/新终端 Python 依赖自动安装（只装到可写目录，已就绪时零安装）。

检测顺序：
  1. 当前解释器已能导入且版本满足 → 不安装；
  2. 环境变量 TAS_DEPS_DIR 指定的依赖目录 → 就绪则直接用；
  3. 仓库父目录的共享 _deps（本工作区已有）→ 就绪则直接用；
  4. 项目专属运行时目录（默认 <repo 父目录>/.tas_runtime/<repo>-<hash>，
     不可写则回退用户主目录 ~/.tas_runtime/...）→ 用当前 Python 的 pip
     --target 安装到这里；不写系统 Python、不写 Program Files、不需要管理员权限。

同一机器/同一 Python 指纹已安装后，下次只做轻量导入探测，不重复 pip。
换机/换 Python 解释器/换仓库路径 → 指纹变化 → 首次运行自动安装到新的可写目录。

常用入口在 ``__main__`` 调用 activate_runtime()；也可手工：
  python scripts/bootstrap_env.py check
  python scripts/bootstrap_env.py ensure
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GROUPS = ("core", "cloud")


@dataclass(frozen=True)
class Requirement:
    dist: str
    module: str
    spec: str
    minimum: tuple[int, ...]
    needs_metadata: bool = True


REQUIREMENTS: dict[str, tuple[Requirement, ...]] = {
    "core": (
        Requirement("numpy", "numpy", "numpy>=1.24", (1, 24)),
        Requirement("pandas", "pandas", "pandas>=2.0", (2, 0)),
        Requirement("dulwich", "dulwich", "dulwich>=0.22", (0, 22)),
        Requirement("pytdx", "pytdx", "pytdx>=1.72", (1, 72)),
        Requirement("tdxdata", "tdxdata", "tdxdata>=0.2.13", (0, 2, 13)),
    ),
    "cloud": (
        Requirement("baostock", "baostock", "baostock>=0.8.8", (0, 8, 8), needs_metadata=False),
        Requirement("pymupdf", "fitz", "pymupdf>=1.24", (1, 24)),
        Requirement("pdfplumber", "pdfplumber", "pdfplumber>=0.11", (0, 11)),
    ),
    "dev": (
        Requirement("pytest", "pytest", "pytest>=8", (8,)),
        Requirement("pyflakes", "pyflakes", "pyflakes>=3", (3,)),
    ),
}


class BootstrapError(RuntimeError):
    """依赖自动安装或只读探测失败（消息不带任何凭据）。"""


def _requirements(groups: Iterable[str]) -> tuple[Requirement, ...]:
    selected: list[Requirement] = []
    seen: set[str] = set()
    for group in groups:
        if group not in REQUIREMENTS:
            raise BootstrapError(f"未知依赖组：{group}")
        for req in REQUIREMENTS[group]:
            if req.dist not in seen:
                selected.append(req)
                seen.add(req.dist)
    return tuple(selected)


def _version_tuple(text: str) -> tuple[int, ...]:
    numbers = [int(x) for x in re.findall(r"\d+", text)[:3]]
    return tuple(numbers) if numbers else (0,)


def _version_ok(actual: str, minimum: tuple[int, ...]) -> bool:
    a = list(_version_tuple(actual))
    m = list(minimum)
    n = max(len(a), len(m))
    a += [0] * (n - len(a))
    m += [0] * (n - len(m))
    return a >= m


def missing_requirements(path: Path | None, requirements: Iterable[Requirement]) -> list[str]:
    """探测指定依赖目录（None=当前 sys.path）缺少/过旧的依赖；不安装。"""
    added = False
    entry = str(path) if path is not None else None
    if entry is not None:
        if not Path(entry).is_dir():
            return [req.spec for req in requirements]
        if entry not in sys.path:
            sys.path.insert(0, entry)
            added = True
    try:
        missing: list[str] = []
        for req in requirements:
            try:
                spec = importlib.util.find_spec(req.module)
            except (ImportError, ModuleNotFoundError, ValueError):
                spec = None
            if spec is None:
                missing.append(req.spec + "（不可导入）")
                continue
            if not req.needs_metadata:
                continue
            try:
                actual = importlib.metadata.version(req.dist)
            except importlib.metadata.PackageNotFoundError:
                missing.append(req.spec + "（缺少版本元数据）")
                continue
            if not isinstance(actual, str) or not actual.strip():
                missing.append(req.spec + "（版本元数据不可读）")
                continue
            if not _version_ok(actual, req.minimum):
                missing.append(f"{req.spec}（当前 {actual}）")
        return missing
    finally:
        if added:
            try:
                sys.path.remove(entry)  # type: ignore[arg-type]
            except ValueError:
                pass


def _runtime_base_candidates(repo: Path, override: str | None = None) -> list[Path]:
    key = repo.name + "-" + hashlib.sha1(str(repo).encode("utf-8")).hexdigest()[:8]
    candidates: list[Path] = []
    explicit = override or os.environ.get("TAS_RUNTIME_DIR")
    if explicit:
        candidates.append(Path(explicit).expanduser().resolve())
    else:
        candidates.append(repo.parent / ".tas_runtime" / key)
        candidates.append(Path.home() / ".tas_runtime" / key)
    return candidates


def _runtime_base(repo: Path, override: str | None = None) -> Path:
    candidates = _runtime_base_candidates(repo, override)
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            if os.access(candidate, os.W_OK):
                return candidate.resolve()
        except OSError:
            continue
    raise BootstrapError("找不到可写的运行时目录；请设置 TAS_RUNTIME_DIR 到可写位置")


def environment_fingerprint(repo: Path | str | None = None) -> str:
    """当前机器 + Python 解释器 + 仓库路径的环境指纹（换机/换解释器/换路径会变化）。"""
    repo = Path(repo).resolve() if repo is not None else ROOT
    cache_tag = getattr(sys.implementation, "cache_tag", None) or f"py{sys.version_info.major}{sys.version_info.minor}"
    identity = "|".join(
        [str(repo), platform.node() or "", str(Path(sys.executable).resolve()), sys.version, cache_tag]
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]


def runtime_state_dir(repo: Path | str | None = None, *, create: bool = False) -> Path:
    """环境状态目录：优先已存在的可写候选；create=True 时必要时创建。只读调用不写盘。"""
    repo = Path(repo).resolve() if repo is not None else ROOT
    candidates = _runtime_base_candidates(repo)
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return candidate.resolve()
        except OSError:
            continue
    if create:
        return _runtime_base(repo)
    return candidates[0]


def _deps_dir(repo: Path, base: Path) -> Path:
    cache_tag = getattr(sys.implementation, "cache_tag", None) or f"py{sys.version_info.major}{sys.version_info.minor}"
    fingerprint = environment_fingerprint(repo)
    return base / f"deps-{cache_tag}-{fingerprint}"


def _add_paths_to_process(repo: Path, deps: Path | None) -> None:
    """让当前进程与子进程都能导入仓库与依赖；不写系统 site-packages。"""
    ordered = [str(repo)]
    if deps is not None:
        ordered.append(str(deps))
    for entry in reversed(ordered):
        if entry in sys.path:
            try:
                sys.path.remove(entry)
            except ValueError:
                pass
        sys.path.insert(0, entry)
    current = [part for part in os.environ.get("PYTHONPATH", "").split(os.pathsep) if part]
    merged: list[str] = []
    for part in ordered + current:
        if part and part not in merged:
            merged.append(part)
    os.environ["PYTHONPATH"] = os.pathsep.join(merged)
    if deps is not None:
        os.environ["TAS_ACTIVE_DEPS"] = str(deps)


def _state(base: Path, repo: Path, deps: Path, source: str, groups: Iterable[str]) -> None:
    payload = {
        "schema": 1,
        "repo": str(repo),
        "python": str(Path(sys.executable).resolve()),
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "node": platform.node(),
        "deps_dir": str(deps),
        "source": source,
        "groups": list(groups),
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    path = base / "state.json"
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _candidate_sources(repo: Path) -> list[tuple[str, Path | None, Path | None]]:
    """返回 (source, 依赖路径, 状态基目录)；None 路径表示当前解释器。"""
    candidates: list[tuple[str, Path | None, Path | None]] = [("current-interpreter", None, None)]
    explicit = os.environ.get("TAS_DEPS_DIR")
    if explicit:
        candidates.append(("env:TAS_DEPS_DIR", Path(explicit).expanduser().resolve(), None))
    shared = repo.parent / "_deps"
    if shared.is_dir():
        candidates.append(("sibling:_deps", shared.resolve(), None))
    for base in _runtime_base_candidates(repo):
        deps = _deps_dir(repo, base)
        if deps.is_dir():
            candidates.append(("runtime-cache", deps, base))
    return candidates


def find_ready(repo: Path | str | None = None, groups: Iterable[str] | None = None) -> dict[str, Any] | None:
    """只读：判断是否已有可用环境；返回 {source,deps_dir,groups} 或 None。"""
    repo = Path(repo).resolve() if repo is not None else ROOT
    groups = tuple(groups or DEFAULT_GROUPS)
    reqs = _requirements(groups)
    for source, path, _base in _candidate_sources(repo):
        if missing_requirements(path, reqs) == []:
            return {"source": source, "deps_dir": str(path) if path is not None else None, "groups": list(groups)}
    return None


def _install_with_pip(repo: Path, base: Path, deps: Path, requirements: tuple[Requirement, ...]) -> None:
    """唯一会写盘/联网的动作：pip install --target 到项目专属可写目录。"""
    tmp = base / "tmp"
    cache = base / "pip-cache"
    logs = base / "logs"
    for directory in (deps, tmp, cache, logs):
        directory.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({"TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp), "PIP_CACHE_DIR": str(cache)})
    env.pop("PYTHONPATH", None)  # 不让 pip 子进程继承仓库路径造成干扰
    specs = [req.spec for req in requirements]
    configured = (env.get("TAS_PIP_INDEX_URL") or "").strip()
    attempts: list[str | None] = [configured] if configured else [None, "https://mirrors.aliyun.com/pypi/simple/"]
    history: list[str] = []
    for index in attempts:
        cmd = [
            sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
            "--prefer-binary", "--upgrade", "--target", str(deps), "--cache-dir", str(cache), *specs,
        ]
        if os.environ.get("TAS_PIP_NO_BUILD_ISOLATION") == "1":
            # Windows embeddable Python 的 ._pth 隔离模式忽略 pip build-isolation 的临时 PYTHONPATH；
            # setup.ps1 已把固定 SHA 的 setuptools/wheel 装进同一个私有解释器，这里直接使用它们构建 pytdx。
            cmd.append("--no-build-isolation")
        if index:
            cmd += ["--index-url", index, "--trusted-host", re.sub(r"^https?://([^/]+).*$", r"\1", index)]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        history.append(f"INDEX={index or 'default'} RC={proc.returncode}\nSTDOUT:\n{proc.stdout[-1500:]}\nSTDERR:\n{proc.stderr[-1500:]}")
        if proc.returncode == 0 and not missing_requirements(deps, requirements):
            (logs / "pip-install-last.log").write_text("\n\n".join(history), encoding="utf-8")
            return
    (logs / "pip-install-last.log").write_text("\n\n".join(history), encoding="utf-8")
    raise BootstrapError(
        f"Python 依赖自动安装失败（pip 日志：{logs / 'pip-install-last.log'}）；"
        "可手工运行 python scripts/bootstrap_env.py ensure 或检查网络/镜像 TAS_PIP_INDEX_URL"
    )


def _acquire_lock(base: Path, timeout: float = 600.0) -> tuple[int, Path]:
    lock = base / "bootstrap.lock"
    deadline = time.time() + timeout
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("ascii"))
            return fd, lock
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 15 * 60:
                    lock.unlink()
                    continue
            except OSError:
                pass
            if time.time() >= deadline:
                raise BootstrapError(f"等待其他进程自动安装依赖超时：{lock}")
            time.sleep(0.5)


def ensure_runtime(
    repo: Path | str | None = None,
    *,
    groups: Iterable[str] | None = None,
    auto_install: bool = True,
    quiet: bool = False,
) -> dict[str, Any]:
    """返回就绪的运行时信息；缺失时仅首次安装到项目可写目录。"""
    repo = Path(repo).resolve() if repo is not None else ROOT
    groups = tuple(groups or DEFAULT_GROUPS)
    reqs = _requirements(groups)
    for source, path, base in _candidate_sources(repo):
        if missing_requirements(path, reqs) == []:
            _add_paths_to_process(repo, path)
            if base is not None and path is not None:
                state = base / "state.json"
                if not state.exists():
                    _state(base, repo, path, source, groups)
            return {"source": source, "deps_dir": str(path) if path is not None else None, "groups": list(groups), "installed": False}
    if not auto_install:
        raise BootstrapError("当前 Python 环境缺少依赖，且 auto_install=False；请运行 python scripts/bootstrap_env.py ensure")
    base = _runtime_base(repo)
    deps = _deps_dir(repo, base)
    if not quiet:
        print(f"[Python环境] 检测到新机器/新终端缺少依赖；首次安装到可写目录：{deps}", flush=True)
    fd, lock = _acquire_lock(base)
    try:
        # 双检：其他进程可能刚装好
        if missing_requirements(deps, reqs) == []:
            _state(base, repo, deps, "runtime-cache", groups)
            _add_paths_to_process(repo, deps)
            return {"source": "runtime-cache", "deps_dir": str(deps), "groups": list(groups), "installed": False}
        if not quiet:
            print(f"[Python环境] 自动安装 {len(reqs)} 个依赖（一次性，写入可写目录，不修改系统 Python）…", flush=True)
        _install_with_pip(repo, base, deps, reqs)
        leftover = missing_requirements(deps, reqs)
        if leftover:
            raise BootstrapError("pip 返回成功但依赖仍不完整：" + "；".join(leftover))
        _state(base, repo, deps, "runtime-cache", groups)
        _add_paths_to_process(repo, deps)
        if not quiet:
            print(f"[Python环境] 自动安装完成：{deps}", flush=True)
        return {"source": "runtime-cache", "deps_dir": str(deps), "groups": list(groups), "installed": True}
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            lock.unlink()
        except OSError:
            pass


def activate_runtime(repo: Path | str | None = None, *, quiet: bool = False) -> dict[str, Any]:
    """入口调用：自动检查/首次安装，并设置当前进程及子进程导入路径。"""
    return ensure_runtime(repo, auto_install=True, quiet=quiet)


def activate_runtime_or_exit(repo: Path | str | None = None) -> None:
    """脚本 __main__ 用：失败打印清楚原因并以 2 退出，不把 ImportError 留给后面。"""
    try:
        activate_runtime(repo)
    except Exception as exc:  # noqa: BLE001
        print(f"[Python环境失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bootstrap_env", description="TAS Python 依赖自动安装/就绪检查")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("check", "ensure"):
        p = sub.add_parser(name, help="只读探测" if name == "check" else "首次缺失时自动安装到可写目录")
        p.add_argument("--repo", default=str(ROOT))
        p.add_argument("--groups", default="core,cloud", help="逗号分隔：core,cloud,dev；默认 core,cloud")
        p.add_argument("--json", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    groups = tuple(x.strip() for x in str(args.groups).split(",") if x.strip())
    try:
        if args.action == "check":
            ready = find_ready(args.repo, groups)
            if args.json:
                print(json.dumps({"ready": bool(ready), **(ready or {})}, ensure_ascii=False, indent=2))
            elif ready:
                where = ready["deps_dir"] or "当前解释器"
                print(f"[OK] Python 依赖已就绪（{ready['source']}）：{where}")
            else:
                print("[缺依赖] 当前环境未就绪；首次运行 python scripts/bootstrap_env.py ensure 将自动安装到可写目录")
            return 0 if ready else 1
        info = ensure_runtime(args.repo, groups=groups, quiet=bool(args.json))
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        elif not info.get("installed"):
            where = info["deps_dir"] or "当前解释器"
            print(f"[OK] Python 依赖已就绪（{info['source']}）：{where}；无需安装")
        return 0
    except BootstrapError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
