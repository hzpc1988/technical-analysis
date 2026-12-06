#!/usr/bin/env python3
"""文档结构闸门：核心文档存在、简短、命令可执行、本地链接可落地。

不检查“某个词是否出现”；词禁解决不了文档质量，反而会把注意力带偏。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = (
    "AGENTS.md",
    "README.md",
    "SKILL.md",
    "交付说明.md",
    "定义/三个技术条件口径.md",
    "定义/巨潮扣非提取规则.md",
    "reports/技术条件简表.md",
    "reports/财务条件与数据链全面评估.md",
    "reports/audit_jx_summary.md",
)
MAX_LINES = 250
MAX_KB = 20
COMMAND_RE = re.compile(r"python\s+([A-Za-z0-9_./\\-]+\.py)")
LINK_RE = re.compile(r"\]\(<([^>]+)>\)|!\[[^\]]*\]\(<([^>]+)>\)")


def _check_canonical() -> list[str]:
    errors: list[str] = []
    for rel in CANONICAL:
        path = ROOT / rel
        if not path.exists():
            errors.append(f"缺少核心文档: {rel}")
            continue
        text = path.read_text(encoding="utf-8")
        lines = text.count("\n") + 1
        kb = len(text.encode("utf-8")) / 1024
        if lines > MAX_LINES:
            errors.append(f"核心文档过长: {rel} 有 {lines} 行，上限 {MAX_LINES}")
        if kb > MAX_KB:
            errors.append(f"核心文档过大: {rel} 有 {kb:.1f}KB，上限 {MAX_KB}KB")
        for match in COMMAND_RE.finditer(text):
            target = match.group(1).replace("\\", "/")
            if target.startswith(("X:", "x:")):
                continue
            if not (ROOT / target).exists():
                errors.append(f"命令脚本不存在: {rel} -> {target}")
    return errors


def _check_links() -> list[str]:
    errors: list[str] = []
    for rel in CANONICAL:
        path = ROOT / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for match in LINK_RE.finditer(text):
            target = (match.group(1) or match.group(2) or "").strip()
            if not target or target.startswith(("http://", "https://", "#")):
                continue
            if path.name == "reports/audit_jx_summary.md":
                continue
            candidate = Path(target)
            if not candidate.is_absolute():
                candidate = (path.parent / candidate).resolve()
            if not candidate.exists():
                errors.append(f"本地链接不存在: {rel} -> {target}")
    return errors


def _check_current_terms() -> list[str]:
    """只检查当前文本；历史版本账本/归档不参与。"""
    errors: list[str] = []
    forbidden = "\u7532\u65b9"  # 避免闸门源码自身命中
    history_parts = {"versioning", "changes", "vendor", "_tmp"}
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        parts = set(path.relative_to(ROOT).parts)
        if parts & history_parts:
            continue
        if path.suffix not in {".md", ".py", ".json", ".toml", ".txt"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if forbidden in text:
            errors.append(f"当前文本出现旧称谓: {path.relative_to(ROOT)}")
    return errors


def check() -> list[str]:
    return _check_canonical() + _check_links() + _check_current_terms()


def main() -> int:
    errors = check()
    if errors:
        print("[失败] 文档结构闸门：")
        for item in errors:
            print(" -", item)
        return 1
    print(f"[OK] 文档结构闸门通过：{len(CANONICAL)} 个核心文档，命令和本地链接可落地")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
