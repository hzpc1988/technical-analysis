#!/usr/bin/env python3
"""TAS 云端封存基线的校验、恢复与重新封存。

背景：本地 reports/ 基线来自历史 TDX 财务包、东财/巨潮公告解析与实时行情，
部分证据没有仓内生成器，外部源也会修订，不能诚实承诺“重新联网算出旧基线”。
因此把受保护基线（cleanup_policy 白名单 + 当前 realtime 结果）封存为
确定性 ZIP，跟仓库一起在 Gitee 上版本化：

  python scripts/bootstrap_baseline.py verify    # 校验归档及本地基线 SHA-256
  python scripts/bootstrap_baseline.py init-environment  # 仅新环境首次自动重建（同环境后续跳过）
  python scripts/bootstrap_baseline.py restore   # 手工从归档重建缺失基线（逐文件哈希）
  python scripts/bootstrap_baseline.py snapshot --id tas-baseline-YYYYMMDD

restore/ensure 手工调用：只补缺失，已有内容不同不覆盖。
initialize_environment_baseline() 供开场/选股入口在新机器/新终端首次运行时自动调用，
按环境指纹写初始化状态，同环境后续零扫描跳过；不覆盖现有/正在更新的结果。
全部仅标准库，不联网、不打印凭据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

MANIFEST_REL = "baseline/manifest.json"
ZIP_EPOCH = (2026, 1, 1, 0, 0, 0)
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


class BaselineError(RuntimeError):
    """基线清单/归档/恢复校验失败。"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _is_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        checker = getattr(os.path, "isjunction", None)
        return bool(checker and checker(path))
    except OSError:
        return True


def _safe_rel(name: str) -> str:
    """只允许 reports/ 下普通相对路径；拒绝反斜杠、绝对路径、.. 与空段。"""
    if not isinstance(name, str) or not name or "\\" in name or name.startswith("/"):
        raise BaselineError(f"非法基线路径：{name!r}")
    pure = PurePosixPath(name)
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise BaselineError(f"非法基线路径：{name!r}")
    if not pure.parts or pure.parts[0] != "reports" or len(pure.parts) < 3:
        raise BaselineError(f"基线路径必须在 reports/<组>/ 下：{name!r}")
    return pure.as_posix()


def _manifest_default(root: Path) -> Path:
    return root / MANIFEST_REL


def load_manifest(root: Path | str | None = None, manifest_path: Path | str | None = None) -> dict[str, Any]:
    root = Path(root).resolve() if root is not None else ROOT
    path = Path(manifest_path) if manifest_path is not None else _manifest_default(root)
    if not path.is_absolute():
        path = root / path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineError(f"读取基线清单失败：{path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise BaselineError("基线清单 schema 必须为 1")
    if not isinstance(data.get("files"), dict) or not data["files"]:
        raise BaselineError("基线清单 files 必须非空")
    archive = data.get("archive")
    if not isinstance(archive, dict) or not archive.get("path") or not archive.get("sha256"):
        raise BaselineError("基线清单缺少 archive.path/sha256")
    archive_rel = str(archive["path"]).replace("\\", "/")
    if archive_rel.startswith("/") or "\\" in str(archive["path"]) or ".." in PurePosixPath(archive_rel).parts:
        raise BaselineError("基线 archive.path 不允许绝对路径、反斜杠或 ..")
    for name, meta in data["files"].items():
        _safe_rel(name)
        if not isinstance(meta, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(meta.get("sha256", ""))):
            raise BaselineError(f"基线清单条目 sha256 非法：{name}")
        if not isinstance(meta.get("size"), int) or meta["size"] < 0:
            raise BaselineError(f"基线清单条目 size 非法：{name}")
    return data


def _archive_path(root: Path, manifest: dict[str, Any]) -> Path:
    rel = str(manifest["archive"]["path"])
    path = Path(rel)
    if not path.is_absolute():
        path = root / path
    return path


def _verify_archive_with_manifest(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """校验归档本身：大小/hash、成员集合与顺序无关、每个成员 SHA-256。"""
    archive_path = _archive_path(root, manifest)
    expected_files = manifest["files"]
    if not archive_path.is_file():
        raise BaselineError(f"基线归档不存在：{archive_path}")
    actual_size = archive_path.stat().st_size
    if actual_size != int(manifest["archive"].get("size", -1)):
        raise BaselineError(
            f"基线归档大小不符：expected={manifest['archive'].get('size')} actual={actual_size}"
        )
    actual_sha = sha256_file(archive_path)
    if actual_sha != manifest["archive"]["sha256"]:
        raise BaselineError("基线归档 SHA-256 不符，归档被修改或损坏")
    seen: set[str] = set()
    try:
        with zipfile.ZipFile(archive_path) as zf:
            infos = zf.infolist()
            if len(infos) != len(expected_files):
                raise BaselineError(
                    f"基线归档成员数不符：expected={len(expected_files)} actual={len(infos)}"
                )
            for info in infos:
                name = _safe_rel(info.filename)
                if name in seen:
                    raise BaselineError(f"基线归档成员重复：{name}")
                seen.add(name)
                mode = (info.external_attr >> 16) & 0o170000
                if info.is_dir() or (mode and mode != stat.S_IFREG):
                    raise BaselineError(f"基线归档只允许普通文件：{name}")
                meta = expected_files.get(name)
                if meta is None:
                    raise BaselineError(f"基线归档含清单外成员：{name}")
                if info.file_size != meta["size"]:
                    raise BaselineError(f"归档成员大小不符：{name}")
                digest = hashlib.sha256()
                with zf.open(info) as handle:
                    while True:
                        chunk = handle.read(1024 * 1024)
                        if not chunk:
                            break
                        digest.update(chunk)
                if digest.hexdigest() != meta["sha256"]:
                    raise BaselineError(f"归档成员 SHA-256 不符：{name}")
    except zipfile.BadZipFile as exc:
        raise BaselineError(f"基线归档不是有效 ZIP：{exc}") from exc
    if seen != set(expected_files):
        missing = sorted(set(expected_files) - seen)[:10]
        raise BaselineError(f"基线归档缺少清单成员：{missing}")
    return {
        "ok": True,
        "archive": manifest["archive"]["path"],
        "archive_sha256": actual_sha,
        "file_count": len(expected_files),
        "total_bytes": sum(int(meta["size"]) for meta in expected_files.values()),
    }


def verify_archive(root: Path | str | None = None, manifest_path: Path | str | None = None) -> dict[str, Any]:
    """校验归档本身：大小/hash、成员集合与顺序无关、每个成员 SHA-256。"""
    root = Path(root).resolve() if root is not None else ROOT
    manifest = load_manifest(root, manifest_path)
    return _verify_archive_with_manifest(root, manifest)


def verify_baseline(
    root: Path | str | None = None, manifest_path: Path | str | None = None
) -> dict[str, Any]:
    """校验归档 + 当前 reports 文件（内容逐字节 SHA-256、大小）。"""
    root = Path(root).resolve() if root is not None else ROOT
    manifest = load_manifest(root, manifest_path)
    archive_result = verify_archive(root, manifest_path)
    missing: list[str] = []
    mismatched: list[str] = []
    for name, meta in manifest["files"].items():
        path = root / name
        if _is_link(path) or not path.is_file():
            missing.append(name)
            continue
        if path.stat().st_size != meta["size"] or sha256_file(path) != meta["sha256"]:
            mismatched.append(name)
    return {
        **archive_result,
        "ok": not missing and not mismatched,
        "missing": missing,
        "mismatched": mismatched,
        "present_ok": len(manifest["files"]) - len(missing) - len(mismatched),
        "total_files": len(manifest["files"]),
    }


def _atomic_write_from_zip(zf: zipfile.ZipFile, member: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".bootstrap-{os.getpid()}.tmp")
    try:
        with zf.open(member) as src, tmp.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(tmp, target)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _restore_members(
    root: Path, manifest: dict[str, Any], names: Iterable[str], *, force_existing_mismatch: bool = False
) -> int:
    _verify_archive_with_manifest(root, manifest)
    archive_path = _archive_path(root, manifest)
    restored = 0
    with zipfile.ZipFile(archive_path) as zf:
        for name in names:
            meta = manifest["files"][name]
            target = root / name
            if target.exists() and not _is_link(target):
                same = target.is_file() and target.stat().st_size == meta["size"] and sha256_file(target) == meta["sha256"]
                if same:
                    continue
                if not force_existing_mismatch:
                    raise BaselineError(
                        f"本地基线文件已存在且内容不同：{name}；如确认要用归档覆盖请加 --force"
                    )
            _atomic_write_from_zip(zf, name, target)
            restored += 1
    return restored


def restore_baseline(
    root: Path | str | None = None,
    manifest_path: Path | str | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """从仓库内封存归档恢复基线。默认拒绝覆盖内容不同的已有文件。"""
    root = Path(root).resolve() if root is not None else ROOT
    manifest = load_manifest(root, manifest_path)
    archive_result = verify_archive(root, manifest_path)
    existing_mismatch: list[str] = []
    missing: list[str] = []
    for name, meta in manifest["files"].items():
        target = root / name
        if not target.is_file() or _is_link(target):
            missing.append(name)
        elif target.stat().st_size != meta["size"] or sha256_file(target) != meta["sha256"]:
            existing_mismatch.append(name)
    if existing_mismatch and not force:
        raise BaselineError(
            "已有基线文件与归档不同：" + ", ".join(existing_mismatch[:8]) + "；如确认覆盖请加 --force"
        )
    restored = _restore_members(root, manifest, missing + existing_mismatch, force_existing_mismatch=True)
    result = verify_baseline(root, manifest_path)
    if not result["ok"]:
        raise BaselineError("恢复后基线校验仍未通过")
    return {
        **archive_result,
        "restored": restored,
        "skipped_identical": len(manifest["files"]) - restored,
        "ok": True,
    }


def ensure_baseline(
    root: Path | str | None = None, manifest_path: Path | str | None = None
) -> int:
    """常用入口自动补齐缺失基线文件；不覆盖任何已有文件（含较新的实时结果）。"""
    root = Path(root).resolve() if root is not None else ROOT
    try:
        manifest = load_manifest(root, manifest_path)
    except BaselineError:
        return 0  # 非基线发行/裁剪使用：不干扰主流程
    missing = [name for name in manifest["files"] if not (root / name).is_file()]
    if not missing:
        return 0
    return _restore_members(root, manifest, missing, force_existing_mismatch=False)


def _environment_state_path(root: Path) -> tuple[Path, str]:
    from scripts import bootstrap_env

    fingerprint = bootstrap_env.environment_fingerprint(root)
    git_dir = root / ".git"
    if git_dir.is_dir():
        # 存在克隆实例的本地 .git：状态放在这里，不进受跟踪树、不随 push；
        # 重新 clone 到同一路径会得到新 .git，旧状态自然不存在，首次自动重建仍会触发。
        return git_dir / "tas_runtime" / f"baseline-env-{fingerprint}.json", fingerprint
    base = bootstrap_env.runtime_state_dir(root, create=False)
    return base / f"baseline-env-{fingerprint}.json", fingerprint


def initialize_environment_baseline(
    root: Path | str | None = None,
    manifest_path: Path | str | None = None,
    *,
    force: bool = False,
    quiet: bool = False,
) -> dict[str, Any]:
    """新机器/新终端首次运行才自动从封存归档重建；同一环境已初始化后只读跳过。

    换机/换 Python/换仓库路径 → 环境指纹变化 → 新状态文件不存在 → 自动重建缺失基线。
    同一环境下后续运行不再扫描/恢复；确实删了基线请显式运行 `restore`（或 `ensure`）。
    状态登记在仓库外可写 `.tas_runtime`；不覆盖任何内容不同的已有文件。
    """
    root = Path(root).resolve() if root is not None else ROOT
    manifest = load_manifest(root, manifest_path)
    state_path, fingerprint = _environment_state_path(root)
    expected = {
        "schema": 1,
        "fingerprint": fingerprint,
        "baseline_id": str(manifest.get("baseline_id") or ""),
        "archive_sha256": manifest["archive"]["sha256"],
    }
    if not force and state_path.is_file():
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            saved = {}
        if all(saved.get(k) == v for k, v in expected.items()):
            return {
                "skipped": True,
                "reason": "environment_already_initialized",
                "fingerprint": fingerprint,
                "state_path": str(state_path),
                "restored": 0,
            }
    archive_result = _verify_archive_with_manifest(root, manifest)
    missing = [name for name, meta in manifest["files"].items() if not (root / name).is_file()]
    restored = _restore_members(root, manifest, missing, force_existing_mismatch=False) if missing else 0
    missing_after: list[str] = []
    mismatched_after: list[str] = []
    for name, meta in manifest["files"].items():
        path = root / name
        if not path.is_file() or _is_link(path):
            missing_after.append(name)
        elif path.stat().st_size != meta["size"] or sha256_file(path) != meta["sha256"]:
            mismatched_after.append(name)
    if missing_after:
        raise BaselineError(f"新环境基线初始化后仍缺失 {len(missing_after)} 个文件")
    from scripts import bootstrap_env

    state_path, fingerprint = _environment_state_path(root)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        **expected,
        "repo": str(root),
        "host": bootstrap_env.platform.node(),
        "python": str(Path(sys.executable).resolve()),
        "python_version": sys.version.split()[0],
        "restored": restored,
        "file_count": len(manifest["files"]),
        "preexisting_mismatch_count": len(mismatched_after),
        "initialized_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    tmp = state_path.with_name(state_path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, state_path)
    if not quiet:
        if restored:
            print(f"[基线] 新环境首次运行：已从云端封存基线重建 {restored} 个文件")
        elif mismatched_after:
            print(f"[基线] 新环境首次运行：已有 {len(mismatched_after)} 个文件与封存基线不同，保留不覆盖")
        else:
            print("[基线] 新环境首次运行：本地基线已完整，校验通过")
    return {
        "skipped": False,
        "restored": restored,
        "file_count": len(manifest["files"]),
        "mismatched": len(mismatched_after),
        "fingerprint": fingerprint,
        "state_path": str(state_path),
        "archive_sha256": archive_result["archive_sha256"],
    }


def baseline_files(root: Path | str | None = None) -> list[Path]:
    """返回应封存/保护的基线文件：策略白名单目录 + 当前 realtime 结果。"""
    root = Path(root).resolve() if root is not None else ROOT
    from scripts import cleanup

    policy = cleanup.load_policy(root / "scripts" / "cleanup_policy.json")
    files: set[Path] = set()
    for name in policy["protected_reports"]:
        directory = root / "reports" / name
        if not directory.is_dir():
            raise BaselineError(f"基线目录不存在：reports/{name}")
        for path in directory.rglob("*"):
            if path.is_file() and not _is_link(path):
                files.add(path)
    realtime = root / "reports" / "realtime"
    keep = cleanup._realtime_keep_for_current_scan(realtime, set(policy["realtime_keep"]))
    for name in sorted(keep):
        path = realtime / name
        if path.is_file() and not _is_link(path):
            files.add(path)
    if not files:
        raise BaselineError("没有可封存的基线文件")
    return sorted(files, key=lambda p: p.relative_to(root).as_posix())


def snapshot_baseline(
    root: Path | str | None = None,
    *,
    baseline_id: str | None = None,
    out_dir: Path | str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """把当前受保护基线封存为确定性 ZIP（条目固定时间）并生成清单。"""
    root = Path(root).resolve() if root is not None else ROOT
    baseline_id = baseline_id or ("tas-baseline-" + datetime.now().strftime("%Y%m%d"))
    if not SAFE_ID.fullmatch(baseline_id):
        raise BaselineError("baseline_id 只允许字母/数字/._-，最长 80")
    files = baseline_files(root)
    out = Path(out_dir) if out_dir is not None else root / "baseline"
    if not out.is_absolute():
        out = root / out
    out.mkdir(parents=True, exist_ok=True)
    archive_path = out / f"{baseline_id}.zip"
    tmp = archive_path.with_name(archive_path.name + ".tmp")
    total = 0
    meta_files: dict[str, dict[str, Any]] = {}
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9, allowZip64=True) as zf:
            for source in files:
                rel = source.relative_to(root).as_posix()
                _safe_rel(rel)
                stat_result = source.stat()
                total += stat_result.st_size
                meta_files[rel] = {"sha256": sha256_file(source), "size": stat_result.st_size}
                info = zipfile.ZipInfo(rel, date_time=ZIP_EPOCH)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                info.create_system = 3
                with source.open("rb") as src, zf.open(info, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
        os.replace(tmp, archive_path)
    finally:
        if tmp.exists():
            tmp.unlink()
    if not archive_path.is_relative_to(root):
        raise BaselineError("snapshot 的 out_dir 必须在仓库根内，才能生成可移植的清单路径")
    archive_rel = archive_path.relative_to(root).as_posix()
    manifest = {
        "schema": 1,
        "baseline_id": baseline_id,
        "created_at": created_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "description": "TAS 云端封存基线：受保护 reports 白名单 + 当前 realtime 选股报告与结构化数据；用于逐文件 SHA-256 校验和从零恢复。",
        "archive": {
            "path": archive_rel,
            "sha256": sha256_file(archive_path),
            "size": archive_path.stat().st_size,
            "format": "zip-deflate",
            "entry_mtime": list(ZIP_EPOCH),
        },
        "file_count": len(meta_files),
        "total_bytes": total,
        "files": dict(sorted(meta_files.items())),
    }
    manifest_path = out / "manifest.json"
    manifest_tmp = manifest_path.with_name(manifest_path.name + ".tmp")
    manifest_tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(manifest_tmp, manifest_path)
    return manifest


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bootstrap_baseline", description="TAS 云端基线校验/恢复/封存")
    parser.add_argument("--root", default=str(ROOT), help="仓库根（默认本脚本上级目录）")
    parser.add_argument("--manifest", default=None, help="清单路径（默认 <root>/baseline/manifest.json）")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("verify", help="校验归档与本地基线 SHA-256")
    sub.add_parser("ensure", help="只补缺失基线文件")
    p_init = sub.add_parser("init-environment", help="新环境首次运行：自动从云端封存基线初始化（同环境后续跳过）")
    p_init.add_argument("--force", action="store_true", help="忽略本环境已初始化标记，重新校验/补齐")
    p_restore = sub.add_parser("restore", help="从云端封存归档恢复基线")
    p_restore.add_argument("--force", action="store_true", help="覆盖内容不同的已有基线文件")
    p_snapshot = sub.add_parser("snapshot", help="把当前受保护基线封存为 ZIP 并写清单")
    p_snapshot.add_argument("--id", dest="baseline_id", default=None)
    p_snapshot.add_argument("--out-dir", default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = Path(args.root).resolve()
    try:
        if args.action == "verify":
            result = verify_baseline(root, args.manifest)
            print(
                f"[{'OK' if result['ok'] else 'DIFF'}] 基线 {result['file_count']} 个文件，"
                f"归档 {result['archive']} 校验通过；本地一致 {result['present_ok']}/{result['total_files']}，"
                f"缺失 {len(result['missing'])}，不同 {len(result['mismatched'])}"
            )
            for name in result["missing"][:10]:
                print("  缺失:", name)
            for name in result["mismatched"][:10]:
                print("  不同:", name)
            return 0 if result["ok"] else 1
        if args.action == "ensure":
            restored = ensure_baseline(root, args.manifest)
            print(f"[OK] 基线缺失文件已补齐 {restored} 个" if restored else "[OK] 本地基线文件齐全，无需补齐")
            return 0
        if args.action == "init-environment":
            result = initialize_environment_baseline(root, args.manifest, force=args.force)
            if result.get("skipped"):
                print("[OK] 当前环境已完成基线初始化，自动重建跳过")
            return 0
        if args.action == "restore":
            result = restore_baseline(root, args.manifest, force=args.force)
            print(
                f"[OK] 已从云端封存基线恢复：{result['file_count']} 个文件、"
                f"{result['total_bytes']} 字节；本次写入 {result['restored']}，"
                f"原本一致跳过 {result['skipped_identical']}"
            )
            return 0
        if args.action == "snapshot":
            manifest = snapshot_baseline(root, baseline_id=args.baseline_id, out_dir=args.out_dir)
            print(
                f"[OK] 已封存基线 {manifest['baseline_id']}：{manifest['file_count']} 个文件、"
                f"{manifest['total_bytes']} 字节；归档 {manifest['archive']['size']} 字节 "
                f"sha256={manifest['archive']['sha256'][:16]}…"
            )
            return 0
    except BaselineError as exc:
        print(f"[基线失败] {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
