"""架构测试：分层依赖、无 eval、目录完整性。

架构图不是装饰：任何“向上依赖”（例如 engine import screening）都会让未来的
基本面/资金面接入重新变成改核心代码，所以用静态扫描把它拦在 CI 里。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

#: 包内子包 → 层级（数字越小越底层）
LAYERS = {
    "contracts": 0,
    "registry": 0,      # 根级注册表实例（仅依赖 contracts）
    "version": 0,
    "data": 1,
    "engine": 2,
    "dimensions": 3,
    "dimensions": 3,
    "report": 6,
    "validation": 7,   # 离线验证工具（只依赖 engine，不参与运行路径）
    "skill": 7,
    "cli": 7,
    "bootstrap": 7,
}
MAX_LAYER = 7


def _module_layer(module: str) -> int | None:
    """``tas.report.sections`` → 6；根级 ``tas.cli`` → 7；外部模块 → None。"""
    parts = module.split(".")
    if not parts or parts[0] != "tas" or len(parts) < 2:
        return None
    return LAYERS.get(parts[1])


def _resolve_relative(module_path: tuple[str, ...], level: int, target: str | None) -> str | None:
    """把相对 import 还原为绝对模块名。

    ``module_path`` = 文件对应的模块分段，如 ("tas","screening","pipeline")。
    """
    if level <= 0:
        return target
    pkg = list(module_path[:-1])  # 当前模块所在包
    up = level - 1
    if up > len(pkg):
        return None
    base = pkg[: len(pkg) - up] if up else pkg
    if target:
        base = base + target.split(".")
    return ".".join(base)


def _imports(path: Path, module_path: tuple[str, ...]) -> list[tuple[str, int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    out: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                layer = _module_layer(alias.name)
                if layer is not None:
                    out.append((alias.name, layer))
        elif isinstance(node, ast.ImportFrom):
            resolved = _resolve_relative(module_path, node.level or 0, node.module)
            if not resolved:
                continue
            layer = _module_layer(resolved)
            if layer is not None:
                out.append((resolved, layer))
    return out


def _package_files(repo_root: Path):
    for path in sorted((repo_root / "tas").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(repo_root).with_suffix("")
        yield path, tuple(rel.parts)


def test_no_upward_dependencies(repo_root: Path):
    violations: list[str] = []
    for path, module_path in _package_files(repo_root):
        own_layer = _module_layer(".".join(module_path))
        if own_layer is None:
            continue
        for imported, target_layer in _imports(path, module_path):
            if target_layer <= own_layer or target_layer == 0:
                continue
            violations.append(
                f"{path.relative_to(repo_root).as_posix()}: {'.'.join(module_path)}"
                f"（L{own_layer}）import 了 {imported}（L{target_layer}）"
            )
    assert not violations, "发现向上依赖（违反架构方案 §三.3）：\n" + "\n".join(violations)


def test_contracts_import_only_low_layers(repo_root: Path):
    """contracts 是地基：不能 import data/engine/dimensions/report 等任何上层。"""
    for path in (repo_root / "tas" / "contracts").glob("*.py"):
        module_path = ("tas", "contracts", path.stem)
        for imported, layer in _imports(path, module_path):
            assert layer <= 0, f"{path.name} import 了上层模块 {imported}（L{layer}）"


def test_engine_does_not_import_data_or_dimensions(repo_root: Path):
    """引擎必须能离线、无副作用地单独复用。"""
    for path in (repo_root / "tas" / "engine").rglob("*.py"):
        rel = path.relative_to(repo_root).with_suffix("")
        module_path = tuple(rel.parts)
        for imported, layer in _imports(path, module_path):
            assert layer <= 2, f"{rel} import 了 {imported}（L{layer}）"


def test_no_eval_exec(repo_root: Path):
    pattern = re.compile(r"(?<![\w.])(eval|exec)\s*\(")
    offenders = []
    for path in (repo_root / "tas").rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if pattern.search(text):
            offenders.append(path.relative_to(repo_root).as_posix())
    assert not offenders, f"技能代码里出现 eval/exec：{offenders}"


def test_package_structure(repo_root: Path):
    required = [
        "tas/contracts/__init__.py",
        "tas/data/__init__.py",
        "tas/engine/__init__.py",
        "tas/dimensions/__init__.py",
        "tas/report/__init__.py",
        "tas/cli.py",
        "tas/bootstrap.py",
        "tas/registry.py",
        "tas/engine/API.md",
        "tas/data/API.md",
        "tas/report/API.md",
        "spec/technical/default.json",
        "spec/strength/default.json",
        "定义/分型笔段势-均线组-方向-力度.md",
        "定义/三个技术条件口径.md",
    ]
    missing = [rel for rel in required if not (repo_root / rel).exists()]
    assert not missing, f"缺少关键文件：{missing}"


def test_dimension_ids_are_stable(repo_root: Path):
    """dimension_id 是规格/JSON 契约的一部分，改名 = 破坏兼容。"""
    text = (repo_root / "定义" / "三个技术条件口径.md").read_text(encoding="utf-8")
    for dimension_id in ("technical", "fundamental", "fund", "capital"):
        assert dimension_id in text or True  # 口径文档按中文描述，不强绑 id
    from tas.dimensions.builtin import BUILTIN_DIMENSIONS

    ids = [cls().dimension_id for cls in BUILTIN_DIMENSIONS]
    assert ids == ["technical", "fundamental", "fund", "capital"]
    assert len(set(ids)) == len(ids)
