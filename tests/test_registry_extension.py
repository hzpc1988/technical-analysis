"""扩展接口证明：第三方维度/规则/因子/报告段落可以在**不改核心**的情况下接入。

这是本技能“为以后预留接口”的核心验收测试：
- 模拟一个独立技能包（临时 py 文件）实现 `AnalysisDimension` 与 `register(registry)`；
- 通过注册表注入后，直跑选股管线的取数→维度阶段，产出 `DimensionResult`；
- 模拟 entry point 发现路径，验证第三方包无需本技能 import 即可注册。
"""
from __future__ import annotations

import importlib.util
import textwrap
from pathlib import Path

import pytest

from tas.contracts import BarFrame, DimensionStatus, Instrument, Market, Registry
from tas.dimensions.base import AnalysisDimension, DimensionContext

PLUGIN_SOURCE = '''
"""模拟第三方技能包：不 import 本技能核心实现，只依赖 contracts + dimensions.base。"""
from __future__ import annotations

from tas.contracts import DimensionResult, DimensionStatus
from tas.dimensions.base import AnalysisDimension, DimensionContext


class FakeFundamentalDimension(AnalysisDimension):
    dimension_id = "fake_fundamental"
    display_name = "假基本面（测试插件）"
    version = "0.1.0"
    status = "available"
    required_capabilities = ()
    report_sections = ("fake.summary",)

    def analyze(self, ctx: DimensionContext) -> DimensionResult:
        bars = ctx.bars
        return DimensionResult(
            dimension=self.dimension_id,
            version=self.version,
            status=DimensionStatus.OK,
            as_of=ctx.as_of,
            score=88.0,
            factors={"fake.pe_percentile": 0.25},
            evidence=["第三方维度已接入（测试桩）"],
            meta={"bars": len(bars) if bars is not None else 0},
        )


class FakeRule:
    rule_id = "fake.always_pass"
    version = "1.0.0"
    description = "测试规则：永远通过"

    def evaluate(self, candidate, params):
        from tas.screening.rules import RuleOutcome

        return RuleOutcome(passed=True, reason="测试桩")


def register(registry):
    registry.register(FakeFundamentalDimension().dimension_id, FakeFundamentalDimension())
    return None
'''


class _FakeHub:
    def __init__(self, bars: BarFrame):
        self._bars = bars
        self.log: list[str] = []

    def available(self, capability) -> bool:
        return True

    def describe(self):
        return {}

    def get_bars(self, instrument, start="", end=None, adjust="qfq"):
        return BarFrame(
            instrument=instrument,
            frame=self._bars.frame.copy(),
            source="fake",
            adjust=adjust,
            as_of="",
            meta={"synthetic": True},
        )

    def get(self, capability, instrument, **kwargs):  # noqa: ARG002
        from tas.contracts import CapabilityNotAvailable

        raise CapabilityNotAvailable(str(capability), "test")


def _load_plugin(tmp_path: Path):
    path = tmp_path / "fake_fundamental_skill.py"
    path.write_text(textwrap.dedent(PLUGIN_SOURCE), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("fake_fundamental_skill", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_third_party_dimension_registers_and_runs(tmp_path, synthetic_bars):
    module = _load_plugin(tmp_path)
    local_registry: Registry = Registry("fake_dimensions")
    module.register(local_registry)
    assert "fake_fundamental" in local_registry
    assert "fake_fundamental" not in __import__("tas.registry", fromlist=["x"]).DIMENSIONS

    hub = _FakeHub(synthetic_bars)
    instruments = [Instrument("sh600519", Market.CN)]
    from tas.screening.pipeline import analyze_instruments

    candidates = analyze_instruments(
        instruments,
        hub,
        {"fake_fundamental": {}},
        enabled=("fake_fundamental",),
        dimensions=local_registry,
        workers=1,
    )
    assert len(candidates) == 1
    result = candidates[0].dimensions["fake_fundamental"]
    assert result.status is DimensionStatus.OK
    assert result.score == 88.0
    assert result.factors["fake.pe_percentile"] == 0.25
    # 关键：核心注册表没有被污染
    from tas.registry import DIMENSIONS

    assert "fake_fundamental" not in DIMENSIONS


def test_third_party_rule_protocol(tmp_path, synthetic_bars):
    module = _load_plugin(tmp_path)
    from tas.contracts import Candidate
    from tas.screening.rules import RuleOutcome

    rule = module.FakeRule()
    assert rule.rule_id == "fake.always_pass"
    outcome = rule.evaluate(Candidate(instrument=Instrument("sh600519")), {})
    assert isinstance(outcome, RuleOutcome)
    assert outcome.passed is True


def test_entry_point_discovery_plumbing(monkeypatch, tmp_path):
    """第三方包只要声明 entry point（值为 register(registry)），无需本技能 import。"""
    module = _load_plugin(tmp_path)
    registry: Registry = Registry("thirdparty", entry_point_group="tas.test_dimensions")

    class FakeEntryPoint:
        name = "fake_fundamental"

        def load(self):
            return module.register

    import tas.contracts.registry as registry_module

    monkeypatch.setattr(registry_module.importlib_metadata, "entry_points", lambda group: [FakeEntryPoint()])
    new_keys = registry.discover()
    assert new_keys == ["fake_fundamental"]
    assert registry.get("fake_fundamental").display_name.startswith("假基本面")


def test_plugin_can_be_unregistered(tmp_path):
    """卸载插件后不残留（热插拔/测试隔离）。"""
    module = _load_plugin(tmp_path)
    registry: Registry = Registry("tmp")
    module.register(registry)
    registry.unregister("fake_fundamental")
    assert "fake_fundamental" not in registry


def test_dimension_protocol_requires_dimension_id():
    """没声明 dimension_id 的维度类在定义时就被拒绝（防止契约 id 漂移）。"""
    with pytest.raises(TypeError):

        class Broken(AnalysisDimension):
            def analyze(self, ctx):  # pragma: no cover - 不应被调用
                raise AssertionError
