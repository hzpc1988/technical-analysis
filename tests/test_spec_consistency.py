"""规格与默认值一致性：engine/维度里的兜底默认值必须与 spec/*.json 逐字段一致。

engine 与 dimensions 是纯计算层，**不读文件**（架构约束）；兜底默认值放在代码里。
一旦规格变更而忘记同步代码默认值，“不传规格”与“传规格”会算出不同口径——
这是最隐蔽的一种口径分叉。本测试把它钉死。
"""
from __future__ import annotations

import json
from pathlib import Path

from tas.dimensions.technical import DEFAULT_PARAMS, resolve_params
from tas.engine.strength import DEFAULT_SPEC_VERSION, DEFAULT_STRENGTH_SPEC


def _load(repo_root: Path, rel: str) -> dict:
    return json.loads((repo_root / rel).read_text(encoding="utf-8"))


def test_strength_defaults_match_spec(repo_root: Path):
    spec = _load(repo_root, "spec/strength/default.json")
    params = spec["params"]
    for key, value in DEFAULT_STRENGTH_SPEC.items():
        assert key in params, f"spec/strength/default.json 缺参数 {key}"
        assert params[key] == value, f"力度参数 {key}：spec={params[key]!r} vs 代码默认={value!r}"
    assert str(spec["spec_version"]) == DEFAULT_SPEC_VERSION


def test_technical_defaults_match_spec(repo_root: Path):
    spec = _load(repo_root, "spec/technical/default.json")
    params = spec["params"]
    for key in ("group_set", "N", "start", "min_bars"):
        assert params[key] == DEFAULT_PARAMS[key], f"技术面参数 {key} 不一致"
    assert spec["spec_id"] == DEFAULT_PARAMS["spec_id"]
    # 发布时规格内容变化会自动 spec_version +1；只需要不低于代码默认值
    assert spec["spec_version"] >= DEFAULT_PARAMS["spec_version"]


def test_technical_resolve_params_accepts_spec_shape(repo_root: Path):
    """维度层必须能吃下 spec 层解析后的形状（包含内联的 strength_spec 参数）。"""
    spec = _load(repo_root, "spec/technical/default.json")
    config = dict(spec["params"])
    config["strength_spec"] = _load(repo_root, "spec/strength/default.json")
    params = resolve_params(config)
    assert params["group_set"] == "第1组"
    assert params["strength_spec"]["params"]["weak_ratio"] == 0.8


def test_removed_selection_specs_are_gone(repo_root: Path):
    """评分/选股等未要求功能已清理：不应残留选股/股票池规格。"""
    assert not (repo_root / "spec" / "selection").exists()
    assert not (repo_root / "spec" / "universe").exists()
