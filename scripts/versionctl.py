#!/usr/bin/env python3
"""versionctl.py —— TAS 版本管理 V2（三轨五轴 / 列车 + 内容寻址 + 片段账本）。

为什么不是“再加一个 bump 脚本”：当迭代从几百次涨到几千、每天多 AI 并行时，
单文件 CHANGELOG、N 处版本载体手工同步、整树 version_lock 都会先崩。本工具把版本管理
拆成三条轨道，改要求的成本从“改代码”降为“改 versioning.json/写一个片段”：

一、**迭代轨（不升版本号）**
    · ``versionctl change``：一次改动 = 一个 JSON 片段（changes/），互不冲突；
    · 追加哈希链账本（versioning/ledger.jsonl），每次迭代可追溯、可校验；
    · 开发版本自动派生：``<最近发布>+dev.<seq>.<hash8>``，**永不手工 bump**。

二、**发布轨（列车聚合，多轴升版）**
    · ``versionctl release``：聚合片段 → 按变更类型自动算 skill SemVer / contract 升号 /
      spec_version 升号 → 生成不可变 ``versioning/releases/<train>/manifest.json``
      （全量文件 sha256 + 内容寻址 blob）+ notes.md + checksums.txt；
    · 更新全部版本载体、CHANGELOG（只在发布时写一次）、归档片段、压缩旧 notes；
    · 原子提交：先写 .partial，再写 manifest 作为提交点，最后原子切 current.json；
    · 有 git（系统 git 或纯 Python dulwich）则自动 commit + tag；无 git 也完整可用。

三、**生态轨（多技能协同）**
    · 每次发布可在 ``skills.lock.json`` 登记（train_id + skill/contract/spec/docs 指纹）；
    · 其它技能用同一 train_id 对齐，组合报告/组合选股读取 lock，保证同一批版本。

命令（全部支持 ``--json``，供 AI agent 直接消费）::

    python scripts/versionctl.py status
    python scripts/versionctl.py change --kind feat --scope versioning --note "说明"
    python scripts/versionctl.py release --bump auto [--dry-run] [--skip-gates]
    python scripts/versionctl.py verify [--full]
    python scripts/versionctl.py log -n 20
    python scripts/versionctl.py diff v1.0.0 v1.1.0
    python scripts/versionctl.py restore v1.0.0 --to <目录> [--force]
    python scripts/versionctl.py carriers
    python scripts/versionctl.py init-baseline --note "说明"

设计纪律：**发布是唯一升版本号的入口**；其余任何操作都不改版本载体。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(ROOT)

PYTHON = sys.executable
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_LEDGER_HASH_FIELDS = ("seq", "type", "ts", "parent", "payload_hash")


# ---------------------------------------------------------------------------
# 基础工具：哈希 / JSON / 原子写 / 语义化版本
# ---------------------------------------------------------------------------
def now_iso() -> str:
    return dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def today_compact() -> str:
    return dt.date.today().strftime("%Y.%m.%d")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_json(obj: Any) -> str:
    return sha256_bytes(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, obj: Any, *, indent: int = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=indent) + "\n")


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def parse_semver(text: str) -> Tuple[int, int, int]:
    match = SEMVER_RE.match(str(text).strip())
    if not match:
        raise ValueError(f"不是合法 SemVer：{text!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def bump_semver(version: str, kind: str) -> str:
    major, minor, patch = parse_semver(version)
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    if kind == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if kind == "none":
        return f"{major}.{minor}.{patch}"
    raise ValueError(f"未知 bump 类型：{kind!r}")


_BUMP_ORDER = {"none": 0, "patch": 1, "minor": 2, "major": 3}


def max_bump(kinds: Iterable[str], default: str = "none") -> str:
    best = default
    for kind in kinds:
        if kind in _BUMP_ORDER and _BUMP_ORDER[kind] > _BUMP_ORDER[best]:
            best = kind
    return best


def rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _decode_obj(data: bytes) -> bytes:
    return zlib.decompress(data)


def _encode_obj(data: bytes) -> bytes:
    return zlib.compress(data, 9)


# ---------------------------------------------------------------------------
# 版本管理主体
# ---------------------------------------------------------------------------
class VersioningError(Exception):
    """版本管理操作失败（中文原因，CLI 退出码 1）。"""


class Versioning:
    """一个技能仓库的版本管理上下文。测试可传任意临时仓库目录。"""

    def __init__(self, root: Path, policy: Optional[dict] = None) -> None:
        self.root = Path(root).resolve()
        self.policy = policy or read_json(self.root / "versioning.json")
        if not isinstance(self.policy, dict) or "skill" not in self.policy:
            raise VersioningError(f"{self.root} 缺少合法 versioning.json（策略文件）")
        store = self.policy.get("store", {})
        self.state_dir = self.root / "versioning"
        self.objects_dir = self.root / store.get("objects_dir", "versioning/objects")
        self.releases_dir = self.root / store.get("releases_dir", "versioning/releases")
        self.current_path = self.root / store.get("current_path", "versioning/current.json")
        self.changes_dir = self.root / store.get("changes_dir", "changes")
        self.changes_archive_dir = self.root / store.get("changes_archive_dir", "changes/archive")
        self.ledger_path = self.root / self.policy.get("ledger", {}).get("path", "versioning/ledger.jsonl")
        self._lock_fh = None
        self._lock_path = self.state_dir / ".lock"

    # -- 基础信息 ----------------------------------------------------------
    @property
    def version_file(self) -> Path:
        return self.root / self.policy["skill"].get("version_file", "VERSION")

    @property
    def contract_file(self) -> Path:
        return self.root / self.policy.get("contract", {}).get("file", "tas/version.py")

    def skill_version(self) -> str:
        text = self.version_file.read_text(encoding="utf-8").strip()
        parse_semver(text)
        return text

    def contract_version(self) -> int:
        pattern = self.policy.get("contract", {}).get("pattern", r"CONTRACT_VERSION\s*=\s*(\d+)")
        match = re.search(pattern, self.contract_file.read_text(encoding="utf-8"))
        if not match:
            raise VersioningError(f"{self.contract_file.name} 里找不到 CONTRACT_VERSION")
        return int(match.group(1))

    def spec_api_version(self) -> int:
        cfg = self.policy.get("spec", {})
        path = self.root / cfg.get("api_version_file", "tas/version.py")
        match = re.search(cfg.get("api_version_pattern", r"SPEC_API_VERSION\s*=\s*(\d+)"), path.read_text(encoding="utf-8"))
        if not match:
            raise VersioningError("找不到 SPEC_API_VERSION")
        return int(match.group(1))

    def spec_versions(self) -> Dict[str, int]:
        cfg = self.policy.get("spec", {})
        field, id_field = cfg.get("version_field", "spec_version"), cfg.get("id_field", "spec_id")
        out: Dict[str, int] = {}
        for path in sorted(self.root.glob(cfg.get("glob", "spec/**/*.json"))):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and id_field in data and field in data:
                out[f"{data[id_field]}@{data[field]}"] = int(data[field])
        return out

    def dimension_versions(self) -> Dict[str, str]:
        """从 tas/dimensions/*.py 静态提取 ``version = "x.y.z"``（不 import，保持零依赖）。"""
        out: Dict[str, str] = {}
        for path in sorted((self.root / "tas" / "dimensions").glob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            dim = re.search(r'dimension_id\s*=\s*"([^"]+)"', text)
            ver = re.search(r'version\s*=\s*"([0-9][0-9.]*)"', text)
            if dim and ver:
                out[dim.group(1)] = ver.group(1)
        return out

    def docs_sha256(self) -> str:
        parts = []
        for name in ("SKILL.md", "AGENTS.md", "README.md", "财务和技术条件选股Skill方案.md", "论证过程记录.md", "定义/三个技术条件口径.md"):
            path = self.root / name
            if path.exists():
                parts.append(f"{name}:{sha256_file(path)}")
        return sha256_bytes("\n".join(parts).encode("utf-8"))

    def code_fingerprint(self) -> str:
        parts = []
        for path in sorted((self.root / "tas").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            parts.append(f"{rel(self.root, path)}:{sha256_file(path)}")
        return sha256_bytes("\n".join(parts).encode("utf-8"))

    def dev_version(self) -> str:
        """开发版本（不写入载体）：最近发布 + dev.<账本序号>.<当前树指纹前 8 位>。"""
        current = read_json(self.current_path, {}) or {}
        base = current.get("skill_version") or self.skill_version()
        seq = len(self.load_ledger()) + 1
        return f"{base}+dev.{seq}.{self.tree_fingerprint()[:8]}"

    # -- 文件集 ------------------------------------------------------------
    def versioned_files(self) -> List[Path]:
        cfg = self.policy.get("files", {})
        exclude_parts = set(cfg.get("exclude_parts", []))
        exclude_suffix = tuple(cfg.get("exclude_suffix", [".pyc"]))
        exclude_files = set(cfg.get("exclude_files", []))
        out: List[Path] = []
        for name in cfg.get("explicit", []):
            path = self.root / name
            if path.is_file():
                out.append(path)
        for dirname in cfg.get("dirs", []):
            base = self.root / dirname
            if not base.exists():
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                parts = set(rel(self.root, path).split("/"))
                if parts & exclude_parts:
                    continue
                if path.suffix.lower() in exclude_suffix:
                    continue
                out.append(path)
        seen = set()
        result = []
        for path in out:
            rp = rel(self.root, path)
            if rp in exclude_files or rp in seen:
                continue
            seen.add(rp)
            result.append(path)
        return sorted(result, key=lambda p: rel(self.root, p))

    def file_hashes(self) -> Dict[str, str]:
        return {rel(self.root, path): sha256_file(path) for path in self.versioned_files()}

    def tree_fingerprint(self) -> str:
        return sha256_json(self.file_hashes())

    # -- 锁与账本 ----------------------------------------------------------
    def acquire_lock(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._lock_fh = open(self._lock_path, "x", encoding="utf-8")
            self._lock_fh.write(json.dumps({"pid": os.getpid(), "ts": now_iso()}, ensure_ascii=False))
            self._lock_fh.flush()
        except FileExistsError as exc:
            raise VersioningError(
                f"已有版本操作在进行（锁文件 {self._lock_path}）。若确认是残留锁，删除后重试。"
            ) from exc

    def release_lock(self) -> None:
        if self._lock_fh is not None:
            self._lock_fh.close()
            self._lock_fh = None
        try:
            self._lock_path.unlink()
        except OSError:
            pass

    def load_ledger(self) -> List[dict]:
        if not self.ledger_path.exists():
            return []
        entries = []
        for lineno, line in enumerate(self.ledger_path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise VersioningError(f"账本第 {lineno} 行不是合法 JSON：{exc}") from exc
        return entries

    def ledger_hash(self, entry: dict) -> str:
        payload = {key: entry.get(key) for key in _LEDGER_HASH_FIELDS}
        return sha256_json(payload)

    def append_ledger(self, entry: dict) -> dict:
        entries = self.load_ledger()
        entry = dict(entry)
        entry.setdefault("seq", len(entries) + 1)
        entry.setdefault("ts", now_iso())
        entry.setdefault("parent", entries[-1]["hash"] if entries else "")
        entry.setdefault("payload_hash", sha256_json(entry.get("payload", {})))
        entry["hash"] = self.ledger_hash(entry)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ledger_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return entry

    def verify_ledger(self) -> List[str]:
        problems: List[str] = []
        entries = self.load_ledger()
        for index, entry in enumerate(entries):
            expected_parent = entries[index - 1]["hash"] if index else ""
            if entry.get("parent", "") != expected_parent:
                problems.append(f"账本第 {index + 1} 条 parent 不连续")
            if entry.get("payload_hash") != sha256_json(entry.get("payload", {})):
                problems.append(f"账本第 {index + 1} 条 payload 校验失败（内容被篡改）")
            if entry.get("hash") != self.ledger_hash(entry):
                problems.append(f"账本第 {index + 1} 条 hash 校验失败（可能被篡改）")
            if entry.get("seq") != index + 1:
                problems.append(f"账本第 {index + 1} 条 seq 不是 {index + 1}")
        return problems

    # -- 载体读写 ----------------------------------------------------------
    def carriers(self) -> Dict[str, Any]:
        cfg = self.policy["skill"]
        carriers = {}
        for item in cfg.get("carriers", []):
            path = self.root / item["path"]
            text = path.read_text(encoding="utf-8-sig")
            match = re.search(item["pattern"], text, re.MULTILINE)
            carriers[item["path"]] = match.group(0) if match else None
        return carriers

    def check_carriers(self) -> List[str]:
        problems: List[str] = []
        version = self.skill_version()
        for item in self.policy["skill"].get("carriers", []):
            path = self.root / item["path"]
            if not path.exists():
                problems.append(f"版本载体不存在：{item['path']}")
                continue
            text = path.read_text(encoding="utf-8-sig")
            match = re.search(item["pattern"], text, re.MULTILINE)
            if not match:
                problems.append(f"版本载体未命中：{item['path']}")
                continue
            expected = item["replace"].format(version=version)
            if match.group(0).strip() != expected.strip() and version not in match.group(0):
                problems.append(f"版本载体不一致：{item['path']} 当前 {match.group(0)!r}，期望 {expected!r}")
        return problems

    def set_skill_version(self, version: str) -> None:
        """更新全部 skill 版本载体。

        **先校验再写**：任何一处锚点匹配失败都直接报错，不留下“部分载体已升”的半成品；
        读取用 utf-8-sig（容忍历史文件带 BOM），写出统一为无 BOM UTF-8。
        """
        parse_semver(version)
        updates = []
        for item in self.policy["skill"].get("carriers", []):
            path = self.root / item["path"]
            text = path.read_text(encoding="utf-8-sig")
            flags = re.MULTILINE if "M" in item.get("flags", "") else 0
            replacement = item["replace"].format(version=version)
            new_text, count = re.subn(item["pattern"], replacement, text, count=1, flags=flags)
            if count == 0:
                raise VersioningError(f"升版本失败：{item['path']} 未匹配到版本锚点（先检查文件是否被外部改过）")
            updates.append((path, new_text))
        write_text_atomic(self.version_file, version + "\n")
        for path, new_text in updates:
            write_text_atomic(path, new_text)

    def set_contract_version(self, value: int) -> None:
        cfg = self.policy.get("contract", {})
        path = self.root / cfg.get("file", "tas/version.py")
        text = path.read_text(encoding="utf-8-sig")
        new_text, count = re.subn(cfg.get("pattern", r"CONTRACT_VERSION\s*=\s*(\d+)"), f"CONTRACT_VERSION = {int(value)}", text, count=1)
        if count == 0:
            raise VersioningError("升契约版本失败：找不到 CONTRACT_VERSION")
        write_text_atomic(path, new_text)

    def bump_spec_versions(self, changed_paths: Iterable[str]) -> Dict[str, int]:
        """spec 类变更：把改动到的规格文件 spec_version +1（只动带 spec_id 的文件）。"""
        field = self.policy.get("spec", {}).get("version_field", "spec_version")
        id_field = self.policy.get("spec", {}).get("id_field", "spec_id")
        bumped: Dict[str, int] = {}
        for rel_path in changed_paths:
            if not rel_path.startswith("spec/") or not rel_path.endswith(".json"):
                continue
            path = self.root / rel_path
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or id_field not in data or field not in data:
                continue
            data[field] = int(data[field]) + 1
            write_json_atomic(path, data)
            bumped[rel_path] = data[field]
        return bumped

    # -- 变更片段 ----------------------------------------------------------
    def pending_changes(self) -> List[dict]:
        if not self.changes_dir.exists():
            return []
        out = []
        for path in sorted(self.changes_dir.glob("*.json")):
            try:
                out.append(json.loads(path.read_text(encoding="utf-8")))
            except json.JSONDecodeError as exc:
                raise VersioningError(f"变更片段损坏：{path.name}：{exc}") from exc
        return sorted(out, key=lambda item: item.get("ts", ""))

    def _latest_release_files(self) -> Dict[str, str]:
        current = read_json(self.current_path, {}) or {}
        if not current.get("train_id"):
            return {}
        manifest = read_json(self.releases_dir / current["train_id"] / "manifest.json", {}) or {}
        return {path: info.get("sha256", "") for path, info in (manifest.get("files") or {}).items()}

    def detect_changes(self) -> List[Dict[str, str]]:
        """相对上一个发布检测改动（新增/修改/删除）。"""
        previous = self._latest_release_files()
        current = self.file_hashes()
        changed: List[Dict[str, str]] = []
        for path in sorted(set(previous) | set(current)):
            old, new = previous.get(path), current.get(path)
            if old == new:
                continue
            status = "A" if old is None else ("D" if new is None else "M")
            changed.append({"path": path, "status": status, "sha256": new or ""})
        return changed

    def change(
        self,
        kind: str,
        note: str,
        *,
        scope: str = "",
        files: Optional[Sequence[str]] = None,
        agent: str = "",
        axes_override: Optional[dict] = None,
        dry_run: bool = False,
    ) -> dict:
        kinds_cfg = self.policy.get("change_kinds", {})
        if kind not in kinds_cfg:
            raise VersioningError(f"未知变更类型 {kind!r}；可选 {sorted(kinds_cfg)}")
        if not str(note).strip():
            raise VersioningError("变更说明不能为空（--note）")
        self.acquire_lock()
        try:
            changed = list(files) if files else self.detect_changes()
            # --files 传的是路径，补状态与哈希
            normalized = []
            for item in changed:
                if isinstance(item, str):
                    path = self.root / item
                    normalized.append({"path": item, "status": "M" if path.exists() else "D", "sha256": sha256_file(path) if path.exists() else ""})
                else:
                    normalized.append(dict(item))
            axes = dict(axes_override or {})
            if "skill" not in axes:
                axes["skill"] = kinds_cfg[kind].get("skill", "none")
            if "contract" not in axes and kinds_cfg[kind].get("contract"):
                axes["contract"] = kinds_cfg[kind]["contract"]
            change_id = "chg-" + sha256_json({"kind": kind, "scope": scope, "note": note, "files": normalized})[:16]
            existing = list(self.changes_dir.glob(f"*{change_id}.json")) if self.changes_dir.exists() else []
            if existing:
                return {"ok": True, "id": change_id, "path": rel(self.root, existing[0]), "deduplicated": True}
            record = {
                "schema": 1,
                "id": change_id,
                "ts": now_iso(),
                "kind": kind,
                "scope": scope,
                "note": str(note).strip(),
                "axes": axes,
                "files": normalized,
                "agent": agent or self.policy.get("git", {}).get("author", "unknown"),
                "gates": {},
            }
            if dry_run:
                return {"ok": True, "dry_run": True, "change": record}
            ledger_entry = self.append_ledger({"type": "change", "payload": {"id": change_id, "kind": kind, "scope": scope, "note": record["note"], "axes": axes, "files": len(normalized)}})
            record["ledger"] = {"seq": ledger_entry["seq"], "hash": ledger_entry["hash"]}
            self.changes_dir.mkdir(parents=True, exist_ok=True)
            path = self.changes_dir / f"{record['ts'].replace(':', '').replace('-', '')}-{change_id}.json"
            write_json_atomic(path, record)
            return {"ok": True, "id": change_id, "path": rel(self.root, path), "changed_files": len(normalized), "axes": axes, "ledger_seq": ledger_entry["seq"]}
        finally:
            self.release_lock()

    # -- 发布回滚辅助 ------------------------------------------------------
    @staticmethod
    def _snapshot_paths(paths: Iterable[Path]) -> Dict[str, Optional[bytes]]:
        """发布前备份会被修改的载体/规格/CHANGELOG；门禁失败时原样恢复。"""
        snapshot: Dict[str, Optional[bytes]] = {}
        for path in paths:
            snapshot[str(path)] = path.read_bytes() if path.exists() else None
        return snapshot

    @staticmethod
    def _restore_paths(snapshot: Dict[str, Optional[bytes]]) -> None:
        for name, data in snapshot.items():
            path = Path(name)
            if data is None:
                if path.exists():
                    path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    # -- 发布 --------------------------------------------------------------
    def next_train_id(self) -> str:
        prefix = today_compact()
        used = set()
        if self.releases_dir.exists():
            for path in self.releases_dir.iterdir():
                if path.is_dir() and path.name.startswith(prefix + "-"):
                    try:
                        used.add(int(path.name.rsplit("-", 1)[1]))
                    except ValueError:
                        continue
        return f"{prefix}-{max(used, default=0) + 1}"

    def _run_gate(self, gate: dict) -> dict:
        cmd = [str(part).replace("{python}", PYTHON) for part in gate["cmd"]]
        started = now_iso()
        try:
            proc = subprocess.run(cmd, cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=int(gate.get("timeout_s", 600)))
            tail = (proc.stdout or "")[-800:]
            return {"name": gate.get("name", cmd[-1]), "ok": proc.returncode == 0, "returncode": proc.returncode, "started_at": started, "tail": tail}
        except subprocess.TimeoutExpired:
            return {"name": gate.get("name", cmd[-1]), "ok": False, "returncode": -1, "started_at": started, "tail": "超时"}
        except Exception as exc:  # noqa: BLE001 - 门禁异常一律记失败
            return {"name": gate.get("name", cmd[-1]), "ok": False, "returncode": -1, "started_at": started, "tail": f"{type(exc).__name__}: {exc}"}

    def release(
        self,
        *,
        bump: str = "auto",
        note: str = "",
        train_id: Optional[str] = None,
        dry_run: bool = False,
        skip_gates: bool = False,
        force: bool = False,
        no_git: bool = False,
    ) -> dict:
        """发布 = 唯一升版本入口；**任何一步失败都整体回滚**，不留下半发布状态。

        与 ``_release_impl`` 分工：本方法负责“事务边界”（快照 / 回滚 / 清理半成品），
        内层负责具体发布流程。门禁失败、磁盘错误、异常退出都走同一条回滚路径，
        这样 ``scripts/auto_release.py`` 只需捕获异常并发通知，状态始终一致。
        """
        # 事务快照：版本载体 / 规格 / CHANGELOG / 账本 / current / 完整性清单
        mutation_paths = (
            [self.version_file, self.contract_file, self.root / "CHANGELOG.md",
             self.ledger_path, self.current_path, self.root / "manifest.json"]
            + [self.root / item["path"] for item in self.policy["skill"].get("carriers", [])]
            + sorted((self.root / "spec").rglob("*.json"))
        )
        snapshot = self._snapshot_paths(mutation_paths)
        before_dirs = set()
        if self.releases_dir.exists():
            before_dirs = {p.name for p in self.releases_dir.iterdir() if p.is_dir() and not p.name.startswith(".")}
        before_fragments = {p.name for p in self.changes_dir.glob("*.json")} if self.changes_dir.exists() else set()
        before_archive = {p.name for p in self.changes_archive_dir.iterdir() if p.is_dir()} if self.changes_archive_dir.exists() else set()
        try:
            return self._release_impl(
                bump=bump, note=note, train_id=train_id, dry_run=dry_run,
                skip_gates=skip_gates, force=force, no_git=no_git,
            )
        except BaseException:
            # 1) 恢复所有会被改写的文件（载体/规格/CHANGELOG/账本/current/manifest）
            self._restore_paths(snapshot)
            # 2) 把本次归档的变更片段搬回 changes/（片段是未发布事实，必须保留）
            if self.changes_archive_dir.exists():
                for archive in list(self.changes_archive_dir.iterdir()):
                    if not archive.is_dir() or archive.name in before_archive:
                        continue
                    for fragment in sorted(archive.glob("*.json")):
                        target = self.changes_dir / fragment.name
                        if not target.exists():
                            shutil.move(str(fragment), str(target))
                    try:
                        archive.rmdir()
                    except OSError:
                        pass
            # 3) 删除本次可能创建或写了一半的发布目录与 .partial
            if self.releases_dir.exists():
                for path in list(self.releases_dir.iterdir()):
                    if not path.is_dir():
                        continue
                    if path.name.startswith(".") or path.name not in before_dirs:
                        shutil.rmtree(path, ignore_errors=True)
            # 4) 重建完整性清单（失败不掩盖原始异常）
            try:
                self.rebuild_manifest()
            except Exception:  # noqa: BLE001
                pass
            raise

    def _release_impl(
        self,
        *,
        bump: str = "auto",
        note: str = "",
        train_id: Optional[str] = None,
        dry_run: bool = False,
        skip_gates: bool = False,
        force: bool = False,
        no_git: bool = False,
    ) -> dict:
        self.acquire_lock()
        try:
            changes = self.pending_changes()
            release_cfg = self.policy.get("release", {})
            if not changes and not release_cfg.get("allow_empty", False) and not force:
                raise VersioningError("没有待发布的变更片段（先 versionctl change，或 --force 强制发布）")
            # 1) 计算各轴新版本
            kinds = [item.get("kind", "chore") for item in changes]
            skill_kinds = [item.get("axes", {}).get("skill", "none") for item in changes]
            auto_bump = max_bump(skill_kinds)
            bump_kind = auto_bump if bump == "auto" else bump
            current_skill = self.skill_version()
            next_skill = bump_semver(current_skill, bump_kind)
            contract_bump = any(item.get("axes", {}).get("contract") == "bump" for item in changes)
            current_contract = self.contract_version()
            next_contract = current_contract + 1 if contract_bump else current_contract
            spec_changed = [f["path"] for item in changes for f in item.get("files", [])]
            train = train_id or self.next_train_id()
            if (self.releases_dir / train).exists() and not force:
                raise VersioningError(f"发布列车 {train} 已存在；换 train_id 或 --force")
            plan = {
                "train_id": train,
                "bump": bump_kind,
                "skill_current": current_skill,
                "skill_next": next_skill,
                "contract_current": current_contract,
                "contract_next": next_contract,
                "spec_bump_candidates": sorted({p for p in spec_changed if p.startswith("spec/") and p.endswith(".json")}),
                "changes": len(changes),
                "kinds": kinds,
            }
            if dry_run:
                return {"ok": True, "dry_run": True, "plan": plan}

            # 2) 更新版本载体（发布是唯一升版本入口）
            #    先备份会被改动的文件：门禁失败时整体恢复，避免“版本号已升但发布失败”的半成品。
            mutation_paths = (
                [self.version_file, self.contract_file, self.root / "CHANGELOG.md"]
                + [self.root / item["path"] for item in self.policy["skill"].get("carriers", [])]
                + sorted((self.root / "spec").rglob("*.json"))
            )
            rollback_snapshot = self._snapshot_paths(mutation_paths)
            self.set_skill_version(next_skill)
            if next_contract != current_contract:
                self.set_contract_version(next_contract)
            # 规格文件只要被改动，spec_version 自动 +1（阈值/权重迭代不应该手工改号）
            spec_bumped: Dict[str, int] = self.bump_spec_versions(spec_changed)
            spec_versions = self.spec_versions()
            dimensions = self.dimension_versions()
            created_at = now_iso()
            # 先写 CHANGELOG（发布脚本是唯一写者），保证快照内容 = 发布后内容
            self.append_changelog(
                {
                    "train_id": train,
                    "created_at": created_at,
                    "skill_version": next_skill,
                    "notes": note,
                },
                changes,
            )
            files = self.file_hashes()
            # 3) 内容寻址对象库（相同内容只存一份，去重）
            objects_added = 0
            for path, digest in files.items():
                target = self.objects_dir / digest[:2] / digest
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=digest[:8], suffix=".obj", dir=str(target.parent))
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(_encode_obj((self.root / path).read_bytes()))
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp, target)
                finally:
                    if os.path.exists(tmp):
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
                objects_added += 1
            # 4) 重建完整性 manifest：门禁必须看到“发布后”的一致状态
            self.rebuild_manifest()
            # 5) 门禁
            gates: List[dict] = []
            if not skip_gates and release_cfg.get("require_gates", True):
                try:
                    for gate in release_cfg.get("gates", []):
                        gates.append(self._run_gate(gate))
                    failed = [gate for gate in gates if not gate["ok"]]
                    if failed and not force:
                        raise VersioningError("发布门禁未通过：" + "; ".join(f"{g['name']}(rc={g['returncode']})" for g in failed))
                except VersioningError:
                    # 回滚到发布前状态：不留下“版本号已升、发布未成功”的半成品
                    self._restore_paths(rollback_snapshot)
                    try:
                        self.rebuild_manifest()
                    except Exception:  # noqa: BLE001 - 回滚后的 manifest 重建失败不掩盖原始错误
                        pass
                    raise
            # 5) 生成发布清单
            previous = read_json(self.current_path, {}) or {}
            manifest = {
                "schema": 1,
                "train_id": train,
                "created_at": created_at,
                "previous_train_id": previous.get("train_id", ""),
                "skill_version": next_skill,
                "previous_skill_version": current_skill,
                "contract_version": next_contract,
                "spec_versions": spec_versions,
                "spec_bumped": spec_bumped,
                "dimension_versions": dimensions,
                "change_ids": [item.get("id", "") for item in changes],
                "change_count": len(changes),
                "by_kind": {kind: kinds.count(kind) for kind in sorted(set(kinds))},
                "axes": {"skill": bump_kind, "contract": "bump" if contract_bump else "none", "spec": "bump" if spec_bumped else "none"},
                "files": {path: {"sha256": digest, "size": (self.root / path).stat().st_size} for path, digest in files.items()},
                "file_count": len(files),
                "fingerprints": {
                    "tree": sha256_json(files),
                    "code": self.code_fingerprint(),
                    "docs": self.docs_sha256(),
                    "specs": sha256_json(spec_versions),
                    "dimensions": sha256_json(dimensions),
                },
                "gates": gates,
                "notes": note,
                "policy": {"release_mode": release_cfg.get("mode", "train"), "schema": self.policy.get("schema", 1)},
            }
            release_dir = self.releases_dir / train
            partial = self.releases_dir / f".{train}.partial"
            if partial.exists():
                shutil.rmtree(partial)
            partial.mkdir(parents=True)
            write_json_atomic(partial / "manifest.json", manifest)
            (partial / "notes.md").write_text(self.render_notes(manifest, changes), encoding="utf-8")
            (partial / "checksums.txt").write_text(
                f"{sha256_file(partial / 'manifest.json')}  manifest.json\n{sha256_file(partial / 'notes.md')}  notes.md\n",
                encoding="utf-8",
            )
            if release_dir.exists():
                shutil.rmtree(release_dir)
            os.replace(partial, release_dir)
            # 6) 归档片段（CHANGELOG 已在快照前写入）
            if release_cfg.get("archive_changes", True):
                archive_dir = self.changes_archive_dir / train
                archive_dir.mkdir(parents=True, exist_ok=True)
                for path in sorted(self.changes_dir.glob("*.json")):
                    shutil.move(str(path), str(archive_dir / path.name))
            # 8) 压缩旧 notes（保留最近 N 个明文）
            self.compress_old_notes(int(release_cfg.get("notes_keep_uncompressed", 20)))
            # 9) 原子切 current 指针
            ledger_entries = self.load_ledger()
            current_payload = {
                "train_id": train,
                "skill_version": next_skill,
                "contract_version": next_contract,
                "ledger_seq": len(ledger_entries) + 1,
                "file_count": len(files),
                "tree_fingerprint": manifest["fingerprints"]["tree"],
                "current_path": rel(self.root, release_dir),
            }
            write_json_atomic(self.current_path, current_payload)
            # 11) 账本记录发布（含 git 信息在 commit 后补写 ledger 前先置空）
            release_entry = self.append_ledger({"type": "release", "payload": {"train_id": train, "skill_version": next_skill, "contract_version": next_contract, "change_ids": manifest["change_ids"], "tree": manifest["fingerprints"]["tree"]}})
            # 12) git commit + tag（可选；有 git 能力才做）
            git_info = {"commit": "", "tags": []}
            if not no_git and self.policy.get("git", {}).get("mode", "auto") != "off":
                git_info = self.git_commit_and_tag(train, next_skill, manifest["change_ids"])
                if git_info.get("commit"):
                    write_json_atomic(release_dir / "git.json", {"commit": git_info["commit"], "tags": git_info.get("tags", []), "ts": now_iso()})
            return {
                "ok": True,
                "train_id": train,
                "skill_version": next_skill,
                "contract_version": next_contract,
                "bump": bump_kind,
                "changes": len(changes),
                "files": len(files),
                "objects_added": objects_added,
                "gates": [{"name": g["name"], "ok": g["ok"]} for g in gates],
                "changelog": "CHANGELOG.md",
                "release_dir": rel(self.root, release_dir),
                "git": git_info,
                "ledger_seq": release_entry["seq"],
            }
        finally:
            self.release_lock()

    def render_notes(self, manifest: dict, changes: Sequence[dict]) -> str:
        lines = [f"# {manifest['train_id']} · 技能 v{manifest['skill_version']}", ""]
        lines.append(f"- 契约版本：{manifest['contract_version']}")
        lines.append(f"- 变更片段：{manifest['change_count']} 个；文件：{manifest['file_count']} 个")
        lines.append(f"- 轴变化：skill={manifest['axes']['skill']} / contract={manifest['axes']['contract']} / spec={manifest['axes']['spec']}")
        if manifest.get("notes"):
            lines += ["", f"> {manifest['notes']}"]
        kind_titles = {key: value.get("title", key) for key, value in self.policy.get("change_kinds", {}).items()}
        by_kind: Dict[str, List[dict]] = {}
        for item in changes:
            by_kind.setdefault(item.get("kind", "chore"), []).append(item)
        for kind in ["breaking", "contract", "feat", "fix", "perf", "refactor", "spec", "docs", "test", "chore"]:
            items = by_kind.get(kind)
            if not items:
                continue
            lines += ["", f"## {kind_titles.get(kind, kind)}（{len(items)}）"]
            for item in items:
                scope = f"[{item['scope']}] " if item.get("scope") else ""
                lines.append(f"- {scope}{item.get('note', '')}")
        lines += ["", "## 组合指纹", "", "```json", json.dumps(manifest["fingerprints"], ensure_ascii=False, indent=2), "```", ""]
        return "\n".join(lines)

    def append_changelog(self, manifest: dict, changes: Sequence[dict]) -> None:
        path = self.root / "CHANGELOG.md"
        text = path.read_text(encoding="utf-8") if path.exists() else "# CHANGELOG\n"
        if f"## {manifest['skill_version']}" in text:
            return
        kind_titles = {key: value.get("title", key) for key, value in self.policy.get("change_kinds", {}).items()}
        by_kind: Dict[str, List[dict]] = {}
        for item in changes:
            by_kind.setdefault(item.get("kind", "chore"), []).append(item)
        section = [f"## {manifest['skill_version']}（{manifest['created_at'][:10]}）· 列车 {manifest['train_id']}", ""]
        if manifest.get("notes"):
            section += [f"{manifest['notes']}", ""]
        for kind in ["breaking", "contract", "feat", "fix", "perf", "refactor", "spec", "docs", "test", "chore"]:
            items = by_kind.get(kind)
            if not items:
                continue
            section.append(f"### {kind_titles.get(kind, kind)}")
            for item in items:
                scope = f"[{item['scope']}] " if item.get("scope") else ""
                section.append(f"- {scope}{item.get('note', '')}")
            section.append("")
        marker = "\n## "
        index = text.find("\n## ")
        section_text = "\n".join(section).rstrip()
        if index == -1:
            new_text = text.rstrip() + "\n\n" + section_text + "\n"
        else:
            before = text[:index].rstrip()
            after = text[index + 1:].lstrip("\n")
            new_text = before + "\n\n" + section_text + "\n\n" + after
        write_text_atomic(path, new_text)

    def compress_old_notes(self, keep: int) -> List[str]:
        if not self.releases_dir.exists():
            return []
        release_dirs = sorted([p for p in self.releases_dir.iterdir() if p.is_dir() and not p.name.startswith(".")], key=lambda p: p.name)
        compressed = []
        for directory in release_dirs[:-keep] if keep > 0 else release_dirs:
            notes = directory / "notes.md"
            if notes.exists() and not (directory / "notes.md.gz").exists():
                (directory / "notes.md.gz").write_bytes(zlib.compress(notes.read_bytes(), 9))
                notes.unlink()
                compressed.append(rel(self.root, directory / "notes.md.gz"))
        return compressed

    def rebuild_manifest(self) -> None:
        script = self.root / "scripts" / "build_manifest.py"
        if not script.exists():
            return
        proc = subprocess.run([PYTHON, str(script)], cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise VersioningError(f"重建 manifest 失败：{(proc.stderr or proc.stdout)[-300:]}")

    # -- git 桥（系统 git 优先；否则纯 Python dulwich） ---------------------
    @staticmethod
    def _dulwich_available() -> bool:
        try:
            import dulwich  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def git_info(self) -> dict:
        info = {"available": False, "mode": "", "branch": "", "head": "", "tags": []}
        if (self.root / ".git").exists() and self._dulwich_available():
            try:
                from dulwich.repo import Repo

                repo = Repo(str(self.root))
                try:
                    info.update({"available": True, "mode": "dulwich", "head": repo.head().decode()})
                    refs = repo.get_refs()
                    branch = next((key.decode().replace("refs/heads/", "") for key in refs if key.startswith(b"refs/heads/")), "")
                    info["branch"] = branch
                    info["tags"] = sorted(key.decode().replace("refs/tags/", "") for key in refs if key.startswith(b"refs/tags/"))
                finally:
                    repo.close()
                return info
            except Exception:  # noqa: BLE001
                pass
        try:
            out = subprocess.run(["git", "-C", str(self.root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
            if out.returncode == 0:
                info.update({"available": True, "mode": "git", "head": out.stdout.strip()})
                tags = subprocess.run(["git", "-C", str(self.root), "tag"], capture_output=True, text=True)
                info["tags"] = [t for t in tags.stdout.splitlines() if t]
        except Exception:  # noqa: BLE001
            pass
        return info

    def _sync_git_index(self, desired: Sequence[str]) -> List[str]:
        """让 git index 与当前工作区/发布范围一致：删除已不存在或不该跟踪的条目。

        历史 bug：只 ``porcelain.add`` 新文件，不删除旧条目，导致本地/远端最新树里
        残留已删除的文档。返回值是被删除的路径（便于测试/日志）。
        """
        from dulwich.repo import Repo

        repo = Repo(str(self.root))
        index = repo.open_index()
        keep_exact = {item.replace("\\", "/") for item in desired}
        keep_dirs = {"manifest.json", "versioning", "changes"}
        removed: List[str] = []
        for raw_path in list(index.paths()):
            rel_path = raw_path.decode("utf-8").replace("\\", "/")
            keep = rel_path in keep_exact or any(
                rel_path == base or rel_path.startswith(base + "/") for base in keep_dirs
            )
            if not keep:
                del index[raw_path]
                removed.append(rel_path)
        if removed:
            index.write()
        return sorted(removed)

    def git_commit_and_tag(self, train: str, skill: str, change_ids: Sequence[str]) -> dict:
        info = self.git_info()
        if not info.get("available") or info.get("mode") != "dulwich" or not self.policy.get("git", {}).get("auto_commit", True):
            return {"commit": "", "tags": [], "note": "无可用 git（跳过 commit/tag；发布清单仍完整）"}
        from dulwich import porcelain
        from dulwich.repo import Repo

        paths = [rel(self.root, path) for path in self.versioned_files()]
        for extra in ["manifest.json", "versioning", "changes"]:
            if (self.root / extra).exists():
                paths.append(extra)
        # 先清掉 index 里已删除/不再跟踪的旧路径，否则 commit 会把旧文件留在树里
        removed = self._sync_git_index(paths)
        author = self.policy.get("git", {}).get("author", "TAS Agent <agent@local>").encode("utf-8")
        message = f"release: {train} skill {skill} changes={len(change_ids)}".encode("utf-8")
        try:
            porcelain.add(str(self.root), paths=sorted(set(paths)))
            commit = porcelain.commit(str(self.root), message=message, author=author, committer=author)
            tags = []
            tag_skill = f"{self.policy['git'].get('tag_skill_prefix', 'v')}{skill}"
            tag_train = f"{self.policy['git'].get('tag_train_prefix', 'train-')}{train}"
            for tag in (tag_skill, tag_train):
                try:
                    porcelain.tag_create(str(self.root), tag, message=message, author=author)
                    tags.append(tag)
                except Exception:  # noqa: BLE001 - tag 已存在时不阻断发布
                    tags.append(tag + "(exists)")
            return {"commit": commit.decode(), "tags": tags, "removed_from_index": removed}
        except Exception as exc:  # noqa: BLE001 - git 失败不阻断版本记录
            return {"commit": "", "tags": [], "note": f"git commit 失败（已跳过）：{type(exc).__name__}: {exc}", "removed_from_index": removed}

    # -- 校验 / 状态 / 日志 / 对比 / 恢复 -----------------------------------
    def verify(self, *, full: bool = False) -> dict:
        problems: List[str] = []
        try:
            skill = self.skill_version()
        except VersioningError as exc:
            return {"ok": False, "problems": [str(exc)]}
        problems += self.check_carriers()
        problems += self.verify_ledger()
        # 账本中 change 片段应收敛为已发布或待发布
        pending_ids = {item.get("id") for item in self.pending_changes()}
        for path in sorted(self.changes_dir.glob("*.json")):
            data = read_json(path, {}) or {}
            for field in ("id", "ts", "kind", "note", "files", "axes"):
                if field not in data:
                    problems.append(f"变更片段缺字段 {field}：{path.name}")
        # 规格
        spec_api = self.spec_api_version()
        for path in sorted((self.root / "spec").rglob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                problems.append(f"规格 JSON 损坏：{rel(self.root, path)}：{exc}")
                continue
            if isinstance(data, dict) and "spec_id" in data:
                version = data.get("spec_version")
                if not isinstance(version, int) or version < 1:
                    problems.append(f"规格 spec_version 非法：{rel(self.root, path)}")
                elif version > spec_api:
                    problems.append(f"规格版本超过 SPEC_API_VERSION：{rel(self.root, path)}")
        # 当前发布
        current = read_json(self.current_path, {}) or {}
        train = current.get("train_id")
        if train:
            release_dir = self.releases_dir / train
            manifest = read_json(release_dir / "manifest.json", {}) or {}
            if not manifest:
                problems.append(f"current.json 指向不存在的发布：{train}")
            else:
                if manifest.get("skill_version") != skill:
                    problems.append(f"发布清单 skill_version({manifest.get('skill_version')}) != VERSION({skill})")
                for path, entry in (manifest.get("files") or {}).items():
                    file_path = self.root / path
                    if not file_path.exists():
                        problems.append(f"发布文件缺失：{path}")
                    elif sha256_file(file_path) != entry.get("sha256"):
                        problems.append(f"发布文件哈希不一致：{path}")
                    obj = self.objects_dir / entry["sha256"][:2] / entry["sha256"]
                    if not obj.exists():
                        problems.append(f"内容对象缺失：{path} -> {entry['sha256'][:12]}")
        # 完整性 manifest（可选全量）
        if full:
            script = self.root / "scripts" / "check_integrity.py"
            if script.exists():
                proc = subprocess.run([PYTHON, str(script)], cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", errors="replace")
                if proc.returncode != 0:
                    problems.append("完整性闸门未通过：" + ((proc.stdout or proc.stderr or "").strip()[-500:]))
        return {
            "ok": not problems,
            "problems": problems,
            "skill_version": skill,
            "contract_version": self.contract_version(),
            "train_id": train or "",
            "pending_changes": len(self.pending_changes()),
            "ledger_entries": len(self.load_ledger()),
        }

    def status(self) -> dict:
        current = read_json(self.current_path, {}) or {}
        ledger = self.load_ledger()
        git = self.git_info()
        pending = self.pending_changes()
        diff = self.detect_changes()
        return {
            "root": str(self.root),
            "skill_version": self.skill_version(),
            "dev_version": self.dev_version(),
            "contract_version": self.contract_version(),
            "spec_versions": self.spec_versions(),
            "dimension_versions": self.dimension_versions(),
            "train_id": current.get("train_id", ""),
            "ledger_entries": len(ledger),
            "pending_changes": len(pending),
            "pending_changes_ids": [item.get("id") for item in pending],
            "unreleased_file_diffs": len(diff),
            "fingerprints": {"tree": self.tree_fingerprint(), "code": self.code_fingerprint(), "docs": self.docs_sha256()},
            "git": git,
        }

    def diff(self, version_a: str, version_b: str) -> dict:
        def load(name: str) -> dict:
            if SEMVER_RE.match(name):
                for path in sorted(self.releases_dir.glob("*/manifest.json")):
                    data = read_json(path, {}) or {}
                    if data.get("skill_version") == name:
                        return data
                raise VersioningError(f"找不到版本 {name} 对应的发布")
            manifest = read_json(self.releases_dir / name / "manifest.json", None)
            if manifest is None:
                raise VersioningError(f"找不到发布列车 {name}")
            return manifest

        a, b = load(version_a), load(version_b)
        fa = {path: info["sha256"] for path, info in (a.get("files") or {}).items()}
        fb = {path: info["sha256"] for path, info in (b.get("files") or {}).items()}
        added = sorted(set(fb) - set(fa))
        removed = sorted(set(fa) - set(fb))
        modified = sorted(path for path in set(fa) & set(fb) if fa[path] != fb[path])
        return {
            "a": {"train": a.get("train_id"), "skill": a.get("skill_version"), "contract": a.get("contract_version")},
            "b": {"train": b.get("train_id"), "skill": b.get("skill_version"), "contract": b.get("contract_version")},
            "added": added,
            "removed": removed,
            "modified": modified,
            "counts": {"added": len(added), "removed": len(removed), "modified": len(modified)},
        }

    def restore(self, train: str, target: Path, *, force: bool = False, prune: bool = False) -> dict:
        manifest = read_json(self.releases_dir / train / "manifest.json")
        if not manifest:
            raise VersioningError(f"找不到发布列车 {train}")
        target = Path(target).resolve()
        if target == self.root and not force:
            raise VersioningError("拒绝直接覆盖仓库根目录；如确需就地恢复请加 --force")
        restored = 0
        for path, entry in (manifest.get("files") or {}).items():
            obj = self.objects_dir / entry["sha256"][:2] / entry["sha256"]
            if not obj.exists():
                raise VersioningError(f"内容对象缺失，无法恢复：{path} -> {entry['sha256'][:12]}")
            out_path = target / path
            data = _decode_obj(obj.read_bytes())
            if sha256_bytes(data) != entry["sha256"]:
                raise VersioningError(f"内容对象哈希不符（对象损坏）：{path}")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(data)
            restored += 1
        pruned = 0
        if prune:
            expected = set(manifest.get("files") or {})
            for path in self.versioned_files():
                rp = rel(self.root, path)
                if rp in expected:
                    continue
                if path.exists():
                    path.unlink()
                    pruned += 1
        return {"ok": True, "train_id": train, "target": str(target), "restored": restored, "pruned": pruned}

    def init_baseline(self, note: str = "初始化基线") -> dict:
        """把当前仓库状态记为一个基线发布（不升版本，只登记）。"""
        self.acquire_lock()
        try:
            files = self.file_hashes()
            for path, digest in files.items():
                target = self.objects_dir / digest[:2] / digest
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=digest[:8], suffix=".obj", dir=str(target.parent))
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(_encode_obj((self.root / path).read_bytes()))
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp, target)
                finally:
                    if os.path.exists(tmp):
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
            skill = self.skill_version()
            train = self.next_train_id()
            manifest = {
                "schema": 1,
                "train_id": train,
                "created_at": now_iso(),
                "baseline": True,
                "skill_version": skill,
                "contract_version": self.contract_version(),
                "spec_versions": self.spec_versions(),
                "dimension_versions": self.dimension_versions(),
                "change_ids": [],
                "change_count": 0,
                "axes": {"skill": "baseline", "contract": "baseline", "spec": "baseline"},
                "files": {path: {"sha256": digest, "size": (self.root / path).stat().st_size} for path, digest in files.items()},
                "file_count": len(files),
                "fingerprints": {
                    "tree": sha256_json(files),
                    "code": self.code_fingerprint(),
                    "docs": self.docs_sha256(),
                    "specs": sha256_json(self.spec_versions()),
                    "dimensions": sha256_json(self.dimension_versions()),
                },
                "gates": [],
                "notes": note,
            }
            release_dir = self.releases_dir / train
            if release_dir.exists():
                raise VersioningError(f"基线列车已存在：{train}")
            partial = self.releases_dir / f".{train}.partial"
            partial.mkdir(parents=True)
            write_json_atomic(partial / "manifest.json", manifest)
            (partial / "notes.md").write_text(f"# {train} · 基线 v{skill}\n\n> {note}\n", encoding="utf-8")
            (partial / "checksums.txt").write_text(
                f"{sha256_file(partial / 'manifest.json')}  manifest.json\n{sha256_file(partial / 'notes.md')}  notes.md\n", encoding="utf-8"
            )
            os.replace(partial, release_dir)
            entries = self.load_ledger()
            write_json_atomic(
                self.current_path,
                {"train_id": train, "skill_version": skill, "contract_version": self.contract_version(), "ledger_seq": len(entries) + 1, "file_count": len(files), "tree_fingerprint": manifest["fingerprints"]["tree"]},
            )
            entry = self.append_ledger({"type": "baseline", "payload": {"train_id": train, "skill_version": skill, "tree": manifest["fingerprints"]["tree"], "note": note}})
            return {"ok": True, "train_id": train, "skill_version": skill, "files": len(files), "ledger_seq": entry["seq"]}
        finally:
            self.release_lock()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print(obj: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    else:
        if isinstance(obj, dict):
            for key, value in obj.items():
                if isinstance(value, (dict, list)):
                    print(f"{key}:")
                    print(json.dumps(value, ensure_ascii=False, indent=2))
                else:
                    print(f"{key}: {value}")
        else:
            print(obj)


def _cmd_status(args: argparse.Namespace, v: Versioning) -> int:
    data = v.status()
    if args.json:
        _print(data, True)
    else:
        print(f"技能版本：{data['skill_version']}（开发版 {data['dev_version']}）")
        print(f"契约版本：{data['contract_version']}")
        print(f"当前列车：{data['train_id'] or '（尚未发布）'}")
        print(f"账本条目：{data['ledger_entries']} · 待发布片段：{data['pending_changes']} · 未发布文件差异：{data['unreleased_file_diffs']}")
        print(f"git：{data['git'].get('mode') or '不可用'} · 分支 {data['git'].get('branch') or '—'} · HEAD {data['git'].get('head') or '—'}")
        if data["git"].get("tags"):
            print(f"tags：{', '.join(data['git']['tags'][-6:])}")
        print(f"规格：{', '.join(f'{k}' for k in data['spec_versions']) or '—'}")
        print(f"维度：{', '.join(f'{k}@{v}' for k, v in data['dimension_versions'].items()) or '—'}")
    return 0


def _cmd_change(args: argparse.Namespace, v: Versioning) -> int:
    axes = json.loads(args.axes) if args.axes else None
    try:
        result = v.change(
            args.kind,
            args.note,
            scope=args.scope or "",
            files=args.files,
            agent=args.agent or "",
            axes_override=axes,
            dry_run=args.dry_run,
        )
    except VersioningError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    _print(result, args.json)
    if not args.dry_run and result.get("ok") and not result.get("deduplicated"):
        if not args.json:
            print(f"\n下一步：继续改代码；发布时运行 python scripts/versionctl.py release")
    return 0


def _cmd_release(args: argparse.Namespace, v: Versioning) -> int:
    try:
        result = v.release(
            bump=args.bump,
            note=args.note or "",
            train_id=args.train_id,
            dry_run=args.dry_run,
            skip_gates=args.skip_gates,
            force=args.force,
            no_git=args.no_git,
        )
    except VersioningError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    if args.json:
        _print(result, True)
    else:
        if result.get("dry_run"):
            plan = result["plan"]
            print(f"[dry-run] 列车 {plan['train_id']}：{plan['skill_current']} → {plan['skill_next']}（{plan['bump']}）")
            print(f"          契约 {plan['contract_current']} → {plan['contract_next']}；片段 {plan['changes']} 个")
        else:
            print(f"[完成] 列车 {result['train_id']}：技能 v{result['skill_version']}（{result['bump']}），契约 v{result['contract_version']}")
            print(f"        片段 {result['changes']} 个，文件 {result['files']} 个，新对象 {result['objects_added']} 个")
            if result.get("gates"):
                print("        门禁：" + "，".join(f"{g['name']}={'PASS' if g['ok'] else 'FAIL'}" for g in result["gates"]))
            if result.get("git"):
                print(f"        git：{result['git'].get('commit') or '未提交'} tags={result['git'].get('tags')}")
            print(f"        发布清单：{result['release_dir']}/manifest.json")
    return 0


def _cmd_verify(args: argparse.Namespace, v: Versioning) -> int:
    result = v.verify(full=args.full)
    _print(result, True) if args.json else _print_verify(result)
    return 0 if result["ok"] else 1


def _print_verify(result: dict) -> None:
    if result["ok"]:
        print(f"[OK] 版本一致性校验通过：技能 v{result['skill_version']} · 契约 v{result['contract_version']} · 列车 {result['train_id'] or '—'}")
        print(f"     待发布片段 {result['pending_changes']} 个 · 账本 {result['ledger_entries']} 条")
    else:
        print(f"[FAIL] 校验未通过（{len(result['problems'])} 项）：")
        for item in result["problems"]:
            print(f"  - {item}")


def _cmd_log(args: argparse.Namespace, v: Versioning) -> int:
    entries = v.load_ledger()
    entries = entries[-int(args.number):] if args.number else entries
    if args.json:
        _print(entries, True)
        return 0
    for entry in entries:
        payload = entry.get("payload", {})
        label = payload.get("train_id") or payload.get("id") or ""
        extra = payload.get("kind") or payload.get("skill_version") or ""
        print(f"#{entry['seq']:>4} {entry['ts']} {entry['type']:<8} {label:<24} {extra}")
    return 0


def _cmd_diff(args: argparse.Namespace, v: Versioning) -> int:
    try:
        result = v.diff(args.a, args.b)
    except VersioningError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    if args.json:
        _print(result, True)
        return 0
    print(f"A = {result['a']['train']} / v{result['a']['skill']}    B = {result['b']['train']} / v{result['b']['skill']}")
    for key in ("added", "removed", "modified"):
        print(f"\n{key}（{result['counts'][key]}）：")
        for path in result[key]:
            print(f"  {path}")
    return 0


def _cmd_restore(args: argparse.Namespace, v: Versioning) -> int:
    try:
        result = v.restore(args.train, Path(args.to), force=args.force, prune=args.prune)
    except VersioningError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    _print(result, args.json)
    return 0


def _cmd_carriers(args: argparse.Namespace, v: Versioning) -> int:
    data = {"skill_version": v.skill_version(), "contract_version": v.contract_version(), "carriers": v.carriers(), "problems": v.check_carriers()}
    _print(data, args.json)
    return 0 if not data["problems"] else 1


def _cmd_init_baseline(args: argparse.Namespace, v: Versioning) -> int:
    try:
        result = v.init_baseline(args.note or "初始化基线")
    except VersioningError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    _print(result, args.json)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="versionctl", description="TAS 版本管理 V2：迭代轨 / 发布轨 / 生态轨")
    parser.add_argument("--root", default=str(ROOT), help="仓库根（默认本脚本上级目录）")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="版本状态（技能/契约/列车/账本/git/待发布差异）").set_defaults(func=_cmd_status)

    p = sub.add_parser("change", help="记录一次迭代（片段 + 账本；不升版本）")
    p.add_argument("--kind", required=True, choices=["breaking", "contract", "feat", "fix", "perf", "refactor", "docs", "spec", "test", "chore"])
    p.add_argument("--note", required=True)
    p.add_argument("--scope", default="")
    p.add_argument("--files", nargs="*", default=None, help="显式指定改动文件（默认自动对比上次发布）")
    p.add_argument("--axes", default=None, help="覆盖轴变化 JSON，如 '{\"skill\":\"minor\"}'")
    p.add_argument("--agent", default="")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=_cmd_change)

    p = sub.add_parser("release", help="发布列车：聚合片段、升多轴版本、生成不可变清单")
    p.add_argument("--bump", default="auto", choices=["auto", "major", "minor", "patch", "none"])
    p.add_argument("--note", default="")
    p.add_argument("--train-id", default=None)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--skip-gates", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--no-git", action="store_true", help="跳过 git commit/tag")
    p.set_defaults(func=_cmd_release)

    p = sub.add_parser("verify", help="校验版本载体/账本/片段/发布清单/对象存储")
    p.add_argument("--full", action="store_true", help="额外跑完整性闸门")
    p.set_defaults(func=_cmd_verify)

    p = sub.add_parser("log", help="迭代账本")
    p.add_argument("-n", "--number", type=int, default=20)
    p.set_defaults(func=_cmd_log)

    p = sub.add_parser("diff", help="两个发布之间的文件级差异")
    p.add_argument("a")
    p.add_argument("b")
    p.set_defaults(func=_cmd_diff)

    p = sub.add_parser("restore", help="从内容寻址对象库恢复某个发布（原子写入目标目录）")
    p.add_argument("train")
    p.add_argument("--to", required=True)
    p.add_argument("--force", action="store_true")
    p.add_argument("--prune", action="store_true")
    p.set_defaults(func=_cmd_restore)

    sub.add_parser("carriers", help="查看版本载体一致性").set_defaults(func=_cmd_carriers)

    p = sub.add_parser("init-baseline", help="把当前状态登记为基线发布（不升版本）")
    p.add_argument("--note", default="初始化基线")
    p.set_defaults(func=_cmd_init_baseline)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        v = Versioning(Path(args.root))
    except VersioningError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    try:
        return int(args.func(args, v) or 0)
    except VersioningError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI 兜底：不把堆栈甩给用户
        print(f"[异常] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
