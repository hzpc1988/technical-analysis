#!/usr/bin/env python3
"""生成 `文件索引.md`：逐文件列出路径（简洁中文功能说明）。

为什么不做“把中文写进文件名”：Python import、pytest、打包、脚本路径都依赖文件名；
把 `divergence.py` 改成 `divergence（背离）.py` 会直接坏掉。正确做法是保持文件名不变，
用本索引把“英文路径（中文功能）”对应起来，并由本脚本扫描生成，避免手工漏/旧。

用法::

    python scripts/build_file_index.py            # 生成/刷新 文件索引.md
    python scripts/build_file_index.py --check    # 只校验是否最新（CI/测试用）

索引覆盖：根目录、scripts、spec、tas、tests、vendor、定义；
不收录 .git / reports / versioning / changes / 缓存等运行态或内容寻址对象。
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
INDEX_NAME = "文件索引.md"
EXCLUDE_DIRS = {".git", "reports", "versioning", "changes", "__pycache__", ".pytest_tmp", ".pytest_cache", "cache"}
INCLUDE_DIRS = ("scripts", "spec", "tas", "tests", "vendor", "定义", "docs")

#: 非 Python 文件/特殊文件的中文说明（其余从 docstring/标题自动提取）。
SPECIAL: Dict[str, str] = {
    "VERSION": "当前技能版本号（发布唯一入口写入）",
    "pyproject.toml": "项目元数据与依赖",
    "versioning.json": "版本管理策略：载体/门禁/发布/自动化/发布到 Gitee",
    "analyze.py": "单标的/多标的分析入口",
    "manifest.json": "发布完整性清单：文件哈希",
    ".gitignore": "忽略运行态/缓存/报告/发布状态",
    ".ta-skill.json": "给 AI 的一屏入口说明",
    "文件索引.md": "本文件：英文路径与中文功能索引（脚本生成）",
    "SKILL.md": "技能入口：触发词/范围/边界",
    "AGENTS.md": "AI 开工须知：路由/汇报纪律",
    "README.md": "仓库说明：安装/命令/目录/边界",
    "CHANGELOG.md": "版本变更记录",
    "交付说明.md": "交付物与验收说明",
    "财务和技术条件选股Skill方案.md": "财务和技术条件选股：白话说明、边界、依据与验证",
    "版本管理方案.md": "版本管理：三轨五轴/自动化/Gitee",
    "论证过程记录.md": "设计取舍与验证记录",
    "定义/分型笔段势-均线组-方向-力度.md": "基础口径（交付包 v10，逐字保留）",
    "定义/三个技术条件口径.md": "三个技术条件：方向力度/背离/均线多头 + 验证",
    "spec/technical/default.json": "技术面维度参数（均线组/N/样本下限/力度规格）",
    "spec/strength/default.json": "力度状态阈值规格（可迭代）",
    "tests/fixtures/tencent_600519.json": "腾讯行情响应冻结 fixture（离线测试）",
    "vendor/tdx_quant": "v10 交付包基线代码（只读，供 parity 对拍）",
}
GROUP_TITLES = {
    "根目录": "根目录",
    "scripts": "scripts · 运维/验证/发布脚本",
    "spec": "spec · 规格",
    "tas": "tas · 技能实现",
    "tests": "tests · 离线测试",
    "vendor": "vendor · v10 基线（只读对拍）",
    "定义": "定义 · 权威口径",
}


def iter_files() -> List[Path]:
    files: List[Path] = []
    for path in sorted(ROOT.iterdir()):
        if path.is_file():
            files.append(path)
    for dirname in INCLUDE_DIRS:
        base = ROOT / dirname
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            if any(part in EXCLUDE_DIRS for part in path.relative_to(ROOT).parts):
                continue
            files.append(path)
    # 索引自身即使还没生成也要出现在列表里
    index_path = ROOT / INDEX_NAME
    if index_path not in files:
        files.append(index_path)
    return sorted(set(files), key=lambda p: p.relative_to(ROOT).as_posix())


def _clean(text: str, limit: int = 90) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    text = text.strip("#`*_- ").strip()
    text = text.strip("。.;；,，")
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def describe(path: Path) -> str:
    rel = path.relative_to(ROOT).as_posix()
    for prefix, note in SPECIAL.items():
        if rel == prefix:
            return note
    if rel.startswith("vendor/"):
        return "v10 基线代码（只读，供 parity 对拍）"
    if path.suffix == ".py":
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            doc = ast.get_docstring(tree) or ""
            first = doc.splitlines()[0] if doc else ""
            if first:
                return _clean(first)
        except (SyntaxError, OSError):
            pass
        return _clean(path.stem.replace("_", " "))
    if path.suffix in (".md", ".markdown"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("#"):
                return _clean(line.lstrip("# "))
            if line and not line.startswith((">", "|", "-", "`", "```")):
                return _clean(line)
        return path.stem
    if path.suffix == ".json":
        return "JSON 数据/配置"
    if path.suffix == ".toml":
        return "TOML 配置"
    return "文件"


def group_of(rel: str) -> str:
    if "/" not in rel:
        return "根目录"
    top = rel.split("/", 1)[0]
    return top if top in GROUP_TITLES else "根目录"


def build_index() -> str:
    lines = [
        "# 文件索引",
        "",
        "> 英文文件名保持不变（Python import / pytest / 打包依赖文件名），中文功能说明放在括号里。",
        "> 本文件由 `python scripts/build_file_index.py` 扫描生成；`--check` 可校验是否最新。",
        "",
    ]
    groups: Dict[str, List[str]] = {}
    for path in iter_files():
        rel = path.relative_to(ROOT).as_posix()
        group = group_of(rel)
        desc = describe(path)
        groups.setdefault(group, []).append(f"- `{rel}`（{desc}）")
    order = ["根目录", "scripts", "spec", "tas", "tests", "vendor", "定义"]
    for group in order:
        if group not in groups:
            continue
        lines.append(f"## {GROUP_TITLES.get(group, group)}")
        lines.append("")
        lines.extend(groups[group])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build_file_index", description="生成/校验 文件索引.md")
    parser.add_argument("--check", action="store_true", help="只校验索引是否最新")
    args = parser.parse_args(argv)
    target = ROOT / INDEX_NAME
    expected = build_index()
    if args.check:
        actual = target.read_text(encoding="utf-8") if target.exists() else ""
        if actual != expected:
            print(f"[FAIL] {INDEX_NAME} 不是最新；运行 python scripts/build_file_index.py")
            return 1
        print(f"[OK] {INDEX_NAME} 最新")
        return 0
    target.write_text(expected, encoding="utf-8")
    print(f"[OK] 已生成 {INDEX_NAME}（{len(iter_files())} 个文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
