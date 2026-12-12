#!/usr/bin/env python3
"""密钥扫描：只扫发布清单中的文本，高熵 token 才报；行内可 allow。"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIX = {".py", ".md", ".json", ".toml", ".txt", ".yml", ".yaml", ".ps1", ".sh", ".html"}
PATTERNS = (
    re.compile(r"GITEE_TOKEN\s*=\s*['\"]?([A-Za-z0-9_\-]{16,})"),
    re.compile(r"https?://[^/\s:]+:([^@\s]{16,})@"),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}"),
)


def _entropy(value: str) -> float:
    if not value:
        return 0.0
    counts = {c: value.count(c) for c in set(value)}
    return -sum((n / len(value)) * math.log2(n / len(value)) for n in counts.values())


def _candidates() -> list[Path]:
    manifest = ROOT / "manifest.json"
    out = []
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for rel in (data.get("files") or {}):
            path = ROOT / rel
            if path.is_file() and path.suffix.lower() in TEXT_SUFFIX:
                out.append(path)
    except Exception:
        pass
    if not out:
        for path in ROOT.rglob("*"):
            if path.is_file() and path.suffix.lower() in TEXT_SUFFIX and not any(
                p in path.parts for p in (".git", "reports", "versioning", "_deps", "__pycache__", ".pytest_tmp")
            ):
                out.append(path)
    return sorted(set(out))


def scan(paths: Iterable[Path] | None = None) -> list[str]:
    findings = []
    for path in paths or _candidates():
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            if "secretscan: allow" in line:
                continue
            for pattern in PATTERNS:
                for match in pattern.finditer(line):
                    secret = match.group(1) if match.groups() else match.group(0)
                    if secret.startswith("sk-") or _entropy(secret) >= 3.0:
                        findings.append(f"{path.relative_to(ROOT).as_posix()}:{number}")
                        break
    return findings


def main() -> int:
    findings = scan()
    if findings:
        print("[FAIL] 疑似密钥：")
        print("\n".join("  - " + item for item in findings))
        return 1
    print("[OK] 密钥扫描通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
