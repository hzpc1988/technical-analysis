"""扩展接口证明：第三方维度可以在**不改核心**的情况下接入。

这是“为以后预留接口”的验收测试：
- 模拟独立技能包实现 `AnalysisDimension` 与 `register(registry)`；
- 通过注册表注入后，直接运行维度分析；
- 模拟 entry point 发现路径，验证第三方包无需核心改动即可注册。
"""
from __future__ import annotations

import importlib.util
import textwrap
from pathlib import Path

from tas.contracts import BarFrame, DimensionStatus, Instrument, Market, Registry
from tas.dimensions.base import DimensionContext

PLUGIN_SOURCE = '''
"""模拟第三方技能包：只依赖 contracts + dimensions.base。"""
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
        return DimensionResult(
            dimension=self.dimension_id,
            version=self.version,
            status=DimensionStatus.OK,
            as_of=ctx.as_of,
            readings={"pe": 12.3},
            evidence=["第三方维度已接入（测试桩）"],
        )


def register(registry):
    registry.register(FakeFundamentalDimension().dimension_id, FakeFundamentalDimension())
    return None
'''


class _FakeHub:
    def __init__(self, bars: BarFrame):
        self._bars = bars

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

    dimension_cls = local_registry.get("fake_fundamental")
    ctx = DimensionContext(
        instrument=Instrument("sh600519", Market.CN),
        hub=_FakeHub(synthetic_bars),
        as_of=synthetic_bars.last_date,
        bars=synthetic_bars,
    )
    result = dimension_cls.analyze(ctx)
    assert result.status is DimensionStatus.OK
    assert result.readings["pe"] == 12.3
    # 关键：核心注册表没有被污染
    from tas.registry import DIMENSIONS

    assert "fake_fundamental" not in DIMENSIONS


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
