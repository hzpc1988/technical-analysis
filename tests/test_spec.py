"""规格层测试：三份样例规格可加载、结构校验、planned 维度警告与错误信息。"""
from __future__ import annotations

import copy
import itertools
import json
import os
import shutil
from pathlib import Path

import pytest

from tas.contracts import SpecError
from tas.contracts.registry import Registry
from tas.screening.rules import register_builtin_rules
from tas.screening.spec import (
    DataSpec,
    DimensionSpec,
    ScoringSpec,
    SelectionSpec,
    SelectSpec,
    UniverseSpec,
    describe_spec,
    load_selection_spec,
    load_strength_spec,
    load_technical_spec,
    validate_spec,
)

SAMPLE_SELECTION = "spec/selection/technical_baseline.json"
SAMPLE_TECHNICAL = "spec/technical/default.json"
SAMPLE_STRENGTH = "spec/strength/default.json"

_counter = itertools.count()


@pytest.fixture()
def tmp_work() -> Path:
    """本机 Windows 沙箱不支持 pytest tmp_work（目录 mode 0o700 后不可访问）。

    用仓库内普通权限目录替代，用例结束清理；语义等价于“独立临时目录”。
    """
    base = Path(__file__).resolve().parents[1] / ".pytest_tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"spec-{os.getpid()}-{next(_counter)}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)



# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _base_dict(repo_root: Path) -> dict:
    return json.loads((repo_root / SAMPLE_SELECTION).read_text(encoding="utf-8"))


def _write_spec(tmp_work: Path, data: dict, name: str = "selection_test.json") -> Path:
    path = tmp_work / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _fake_dimension(dimension_id: str, status: str = "available"):
    class FakeDimension:
        def __init__(self):
            self.dimension_id = dimension_id
            self.display_name = dimension_id
            self.version = "1.0.0"
            self.status = status

        def manifest(self):
            return {
                "dimension_id": self.dimension_id,
                "display_name": self.display_name,
                "version": self.version,
                "status": self.status,
            }

    return FakeDimension()


def _dimension_registry(*specs) -> Registry:
    registry = Registry("dimensions")
    for dimension_id, status in specs:
        registry.register(dimension_id, _fake_dimension(dimension_id, status))
    return registry


def _rule_registry() -> Registry:
    registry = Registry("rules")
    register_builtin_rules(registry)
    return registry


# ---------------------------------------------------------------------------
# 样例规格
# ---------------------------------------------------------------------------
class TestSampleSpecs:
    def test_load_selection_sample(self, repo_root):
        spec = load_selection_spec(repo_root / SAMPLE_SELECTION)
        assert isinstance(spec, SelectionSpec)
        assert spec.spec_id == "technical-baseline"
        assert spec.spec_version == 1
        assert spec.status == "draft"
        assert spec.universe.path == "spec/universe/sample_cn.json"
        assert spec.data == DataSpec(start="2018-01-01", adjust="qfq", min_bars=300, as_of=None, workers=4)
        assert set(spec.dimensions) == {"technical", "fundamental", "fund", "capital"}
        assert spec.dimensions["technical"].enabled is True
        assert spec.dimensions["fundamental"].enabled is False
        assert len(spec.filters) == 3
        assert spec.filters[0].rule_id == "bars.min_bars"
        assert spec.filters[0].params == {"min_bars": 300}
        assert spec.scoring.policy == "weighted_dimension_score"
        assert spec.scoring.dimension_weights["technical"] == 1.0
        assert spec.scoring.min_dimension_coverage == 0.5
        assert spec.select.top_n == 20
        assert spec.select.min_score is None
        assert spec.warnings == ()
        assert spec.source_path.endswith("technical_baseline.json")
        assert Path(spec.spec_root) == repo_root.resolve()

    def test_technical_spec_inlined(self, repo_root):
        spec = load_selection_spec(repo_root / SAMPLE_SELECTION)
        config = spec.dimensions["technical"].config
        assert config["group_set"] == "第1组"
        assert config["N"] == 1.0
        assert config["min_bars"] == 300
        assert config["spec_id"] == "technical-default"
        assert config["spec_version"] == 1
        strength = config["strength_spec"]
        assert strength["spec_id"] == "strength-default"
        assert strength["spec_version"] == 1
        assert strength["params"]["weak_ratio"] == 0.8

    def test_load_technical_sample(self, repo_root):
        params = load_technical_spec(repo_root / SAMPLE_TECHNICAL)
        assert params["group_set"] == "第1组"
        assert params["N"] == 1.0
        assert params["start"] == "2018-01-01"
        assert params["min_bars"] == 300
        assert params["spec_id"] == "technical-default"
        assert params["spec_version"] == 1
        assert params["score"]["method"] == "weighted_sum"
        assert params["score"]["weights"]["resonance"] == 0.3
        assert params["score"]["component_range"] == [0, 100]
        assert params["strength_spec"]["params"]["min_segment_bars"] == 3

    def test_load_strength_sample(self, repo_root):
        payload = load_strength_spec(repo_root / SAMPLE_STRENGTH)
        assert payload["spec_id"] == "strength-default"
        assert payload["spec_version"] == 1
        assert payload["params"]["normalization"] == "slow_line"
        assert payload["params"]["weak_ratio"] == 0.8
        assert payload["params"]["strong_ratio"] == 1.2
        assert payload["params"]["state_labels"] == ["极强", "强", "中", "弱", "极弱"]

    def test_spec_as_dict_is_json_serializable(self, repo_root):
        spec = load_selection_spec(repo_root / SAMPLE_SELECTION)
        text = json.dumps(spec.as_dict(), ensure_ascii=False)
        assert "technical-baseline" in text
        assert "strength_spec" in text  # 内联参数进 JSON 清单

    def test_describe_spec(self, repo_root):
        spec = load_selection_spec(repo_root / SAMPLE_SELECTION)
        text = describe_spec(spec)
        assert "technical-baseline" in text
        assert "v1" in text
        assert "bars.min_bars" in text
        assert "Top 20" in text
        assert "不构成" not in text  # 免责声明在报告/摘要，不在规格描述里编造

    def test_deterministic_load(self, repo_root):
        first = load_selection_spec(repo_root / SAMPLE_SELECTION)
        second = load_selection_spec(repo_root / SAMPLE_SELECTION)
        assert first.as_dict() == second.as_dict()


# ---------------------------------------------------------------------------
# 结构校验错误
# ---------------------------------------------------------------------------
class TestSelectionValidationErrors:
    def test_missing_required_key(self, repo_root, tmp_work):
        data = _base_dict(repo_root)
        del data["select"]
        path = _write_spec(tmp_work, data)
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root)
        message = str(info.value)
        assert "select" in message
        assert "缺少必填键" in message

    def test_unknown_top_level_key(self, repo_root, tmp_work):
        data = _base_dict(repo_root)
        data["unknown_field"] = 1
        path = _write_spec(tmp_work, data)
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root)
        message = str(info.value)
        assert "unknown_field" in message
        assert "允许的键" in message

    def test_spec_version_too_high(self, repo_root, tmp_work):
        data = _base_dict(repo_root)
        data["spec_version"] = 99
        path = _write_spec(tmp_work, data)
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root)
        message = str(info.value)
        assert "spec_version" in message
        assert "SPEC_API_VERSION" in message

    @pytest.mark.parametrize(
        "mutate, fragment",
        [
            (lambda d: d["select"].__setitem__("top_n", 0), "top_n"),
            (lambda d: d["data"].__setitem__("min_bars", 0), "min_bars"),
            (lambda d: d["scoring"]["dimension_weights"].__setitem__("technical", -0.5), "权重"),
            (lambda d: d["scoring"]["dimension_weights"].__setitem__("technical", 2.0), "权重"),
            (lambda d: d["scoring"].__setitem__("min_dimension_coverage", 1.5), "min_dimension_coverage"),
            (lambda d: d["scoring"].__setitem__("policy", "make_it_up"), "policy"),
            (lambda d: d["dimensions"]["technical"].__setitem__("enabled", "yes"), "enabled"),
            (lambda d: d["data"].__setitem__("start", "2018/01/01"), "start"),
            (lambda d: d.__setitem__("filters", {}), "filters"),
            (lambda d: d["filters"][0].__setitem__("id", ""), "id"),
            (lambda d: d["scoring"]["dimension_weights"].__setitem__("no_such_dim", 0.5), "no_such_dim"),
            (lambda d: d["select"].__setitem__("min_score", -1), "min_score"),
        ],
    )
    def test_field_errors(self, repo_root, tmp_work, mutate, fragment):
        data = copy.deepcopy(_base_dict(repo_root))
        mutate(data)
        path = _write_spec(tmp_work, data)
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root)
        assert fragment in str(info.value)
        assert "规格文件" in str(info.value)

    def test_missing_spec_file(self, tmp_work, repo_root):
        with pytest.raises(SpecError) as info:
            load_selection_spec(tmp_work / "nope.json", root=repo_root)
        assert "不存在" in str(info.value)

    def test_bad_json(self, tmp_work, repo_root):
        path = tmp_work / "broken.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root)
        assert "JSON" in str(info.value)

    def test_no_enabled_dimension(self, repo_root, tmp_work):
        data = _base_dict(repo_root)
        data["dimensions"]["technical"]["enabled"] = False
        path = _write_spec(tmp_work, data)
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root)
        assert "至少启用一个维度" in str(info.value)


# ---------------------------------------------------------------------------
# 注册表相关校验（注入局部 Registry，不污染全局）
# ---------------------------------------------------------------------------
class TestRegistryValidation:
    def test_unknown_dimension_enabled(self, repo_root, tmp_work):
        data = _base_dict(repo_root)
        path = _write_spec(tmp_work, data)
        registry = Registry("dimensions")  # 空注册表
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root, dimensions=registry)
        assert "未注册" in str(info.value)
        assert "已注册维度" in str(info.value)

    def test_planned_dimension_warning(self, repo_root, tmp_work):
        data = _base_dict(repo_root)
        data["dimensions"]["fundamental"] = {"enabled": True, "spec": None}
        data["scoring"]["dimension_weights"]["fundamental"] = 0.5
        path = _write_spec(tmp_work, data)
        registry = _dimension_registry(("technical", "available"), ("fundamental", "planned"))
        spec = load_selection_spec(path, root=repo_root, dimensions=registry, rules=_rule_registry())
        assert len(spec.warnings) == 1
        assert "fundamental" in spec.warnings[0]
        assert "planned" in spec.warnings[0]

    def test_unknown_rule(self, repo_root, tmp_work):
        data = _base_dict(repo_root)
        data["filters"] = [{"id": "no.such.rule", "params": {}}]
        path = _write_spec(tmp_work, data)
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root, rules=Registry("rules"))
        assert "no.such.rule" in str(info.value)
        assert "已注册规则" in str(info.value)

    def test_unknown_factor(self, repo_root, tmp_work):
        data = _base_dict(repo_root)
        data["scoring"]["factor_weights"] = {"technical.no_such": 0.5}
        path = _write_spec(tmp_work, data)
        with pytest.raises(SpecError) as info:
            load_selection_spec(path, root=repo_root, factors=Registry("factors"))
        assert "technical.no_such" in str(info.value)
        assert "已注册因子" in str(info.value)

    def test_validate_spec_standalone(self, repo_root):
        spec = load_selection_spec(repo_root / SAMPLE_SELECTION)
        registry = _dimension_registry(("technical", "available"))
        assert validate_spec(spec, dimensions=registry) == []
        with pytest.raises(SpecError):
            validate_spec(spec, dimensions=Registry("dimensions"))

    def test_validate_spec_unknown_filter_without_registry_ok(self):
        # 不传注册表时只做结构校验（管线运行前会用注入注册表再校验）
        spec = SelectionSpec(
            spec_id="t",
            spec_version=1,
            status="draft",
            description="",
            universe=UniverseSpec(path="u.json"),
            data=DataSpec(),
            dimensions={"technical": DimensionSpec("technical", enabled=True)},
            filters=(),
            scoring=ScoringSpec(dimension_weights={"technical": 1.0}),
            select=SelectSpec(top_n=5),
        )
        assert validate_spec(spec) == []


# ---------------------------------------------------------------------------
# 技术面 / 力度规格校验
# ---------------------------------------------------------------------------
class TestDimensionSpecFiles:
    def _write_json(self, tmp_work: Path, data: dict, name: str) -> Path:
        path = tmp_work / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def test_technical_unknown_param(self, repo_root, tmp_work):
        data = json.loads((repo_root / SAMPLE_TECHNICAL).read_text(encoding="utf-8"))
        data["params"]["unknown_param"] = 1
        path = self._write_json(tmp_work, data, "technical.json")
        with pytest.raises(SpecError) as info:
            load_technical_spec(path, root=repo_root)
        assert "unknown_param" in str(info.value)

    def test_technical_negative_weight(self, repo_root, tmp_work):
        data = json.loads((repo_root / SAMPLE_TECHNICAL).read_text(encoding="utf-8"))
        data["params"]["score"]["weights"]["resonance"] = -0.3
        path = self._write_json(tmp_work, data, "technical.json")
        with pytest.raises(SpecError) as info:
            load_technical_spec(path, root=repo_root)
        assert "resonance" in str(info.value)

    def test_technical_version_too_high(self, repo_root, tmp_work):
        data = json.loads((repo_root / SAMPLE_TECHNICAL).read_text(encoding="utf-8"))
        data["spec_version"] = 5
        path = self._write_json(tmp_work, data, "technical.json")
        with pytest.raises(SpecError) as info:
            load_technical_spec(path, root=repo_root)
        assert "SPEC_API_VERSION" in str(info.value)

    def test_technical_bad_group_set(self, repo_root, tmp_work):
        data = json.loads((repo_root / SAMPLE_TECHNICAL).read_text(encoding="utf-8"))
        data["params"]["group_set"] = "第9组"
        path = self._write_json(tmp_work, data, "technical.json")
        with pytest.raises(SpecError) as info:
            load_technical_spec(path, root=repo_root)
        assert "均线组" in str(info.value)

    def test_technical_missing_strength_reference(self, repo_root, tmp_work):
        data = json.loads((repo_root / SAMPLE_TECHNICAL).read_text(encoding="utf-8"))
        data["params"]["strength_spec"] = "spec/strength/nope.json"
        path = self._write_json(tmp_work, data, "technical.json")
        with pytest.raises(SpecError) as info:
            load_technical_spec(path, root=repo_root)
        assert "strength_spec" in str(info.value)

    def test_strength_bad_ratio_order(self, repo_root, tmp_work):
        data = json.loads((repo_root / SAMPLE_STRENGTH).read_text(encoding="utf-8"))
        data["params"]["very_weak_ratio"] = 2.0
        path = self._write_json(tmp_work, data, "strength.json")
        with pytest.raises(SpecError) as info:
            load_strength_spec(path, root=repo_root)
        assert "very_weak_ratio" in str(info.value) or "力度阈值" in str(info.value)

    def test_strength_unknown_param(self, repo_root, tmp_work):
        data = json.loads((repo_root / SAMPLE_STRENGTH).read_text(encoding="utf-8"))
        data["params"]["mystery"] = 1
        path = self._write_json(tmp_work, data, "strength.json")
        with pytest.raises(SpecError) as info:
            load_strength_spec(path, root=repo_root)
        assert "mystery" in str(info.value)
