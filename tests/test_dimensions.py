"""维度层测试：技术面维度契约、planned 占位、能力降级、确定性。

不联网：技术面维度吃 conftest 的合成 BarFrame；planned 维度不需要数据。
"""
from __future__ import annotations

import json

import pytest

from tas.contracts import (
    BarFrame,
    Capability,
    DimensionStatus,
    Instrument,
    dumps,
)
from tas.dimensions.base import DimensionContext
from tas.dimensions.builtin import BUILTIN_DIMENSIONS, register_builtins
from tas.dimensions.capital import CapitalDimension
from tas.dimensions.fund import FundDimension
from tas.dimensions.fundamental import FundamentalDimension
from tas.dimensions.technical import TechnicalDimension
from tas.registry import DIMENSIONS


class _FakeHub:
    """只声明能力，不取数（维度测试把 bars 直接放进 ctx）。"""

    def __init__(self, available=True):
        self._available = available
        self.calls = 0

    def available(self, capability) -> bool:  # noqa: ARG002
        return self._available

    def describe(self):
        return {}

    def get_bars(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("测试不应触发真实取数：ctx.bars 已提供")

    def get(self, capability, instrument, **kwargs):  # noqa: ARG002
        from tas.contracts import CapabilityNotAvailable

        raise CapabilityNotAvailable(str(capability), "test")


def _ctx(bars: BarFrame, config=None) -> DimensionContext:
    return DimensionContext(
        instrument=bars.instrument,
        hub=_FakeHub(),
        as_of=bars.last_date,
        config=config or {},
        bars=bars,
    )


class TestTechnicalDimension:
    def test_result_contract(self, synthetic_bars):
        result = TechnicalDimension().analyze(_ctx(synthetic_bars))
        assert result.dimension == "technical"
        assert result.status in (DimensionStatus.OK, DimensionStatus.DEGRADED)
        assert len(result.evidence) >= 5
        assert result.meta["bars"] == len(synthetic_bars)

        readings = result.readings
        for key in ("group_set", "N", "levels", "strength", "segments", "bars", "alignment", "divergences"):
            assert key in readings, key
        assert set(readings["levels"]) == {"分型", "笔", "段", "势"}
        divergences = readings["divergences"]
        assert divergences["direction"] == "both"
        assert set(divergences["levels"]) == {f"DBL_{x}" for x in ("1N", "2N", "4N", "8N", "16N")} | {f"TOP_{x}" for x in ("1N", "2N", "4N", "8N", "16N")}
        for name, item in divergences["levels"].items():
            assert item["direction"] in ("bottom", "top")
            assert "status" in item and "child_group" in item and "parent_group" in item
        assert isinstance(divergences["active"], list)
        assert "config" in divergences and divergences["config"]["fingerprint"]
        summary = readings["divergence_summary"]
        assert summary["active_count"] == len(divergences["active"])
        assert summary["direction_state"] in ("none", "bottom_only", "top_only", "mixed")
        assert "不构成买卖建议" in summary["note"]
        assert any("背离" in item and "底背离" in item for item in result.evidence)
        assert any("背离组合" in item for item in result.evidence)
        alignment = readings["ma_alignment"]
        assert set(alignment["levels"]) == {"JX_32N", "JX_64N", "JX_128N", "JX_256N"}
        assert alignment["config"]["fingerprint"]
        for name, item in alignment["levels"].items():
            assert item["base"] in (32, 64, 128, 256)
            assert item["status"] in ("ok", "no_signal", "no_cross", "insufficient")
        assert any("均线多头" in item for item in result.evidence)
        for level in ("分型", "笔", "段", "势"):
            item = readings["levels"][level]
            assert item["level"] == level
            for field in ("direction", "perm", "state", "dev", "sum_dev", "mean_dev", "window", "valid"):
                assert field in item
            assert len(readings["segments"][level]) <= 3
            strength = readings["strength"]["levels"][level]
            assert "ratio_prev_same" in strength and "state" in strength

    def test_json_serializable(self, synthetic_bars):
        result = TechnicalDimension().analyze(_ctx(synthetic_bars))
        text = dumps(result)
        data = json.loads(text)
        assert data["dimension"] == "technical"
        assert "NaN" not in text

    def test_deterministic(self, synthetic_bars):
        first = TechnicalDimension().analyze(_ctx(synthetic_bars)).as_dict()
        second = TechnicalDimension().analyze(_ctx(synthetic_bars)).as_dict()
        assert first == second

    def test_insufficient_bars_degraded(self, synthetic_bars):
        from tas.dimensions.technical import resolve_params

        params = resolve_params({})
        params["min_bars"] = 10_000
        result = TechnicalDimension().analyze(_ctx(synthetic_bars, params))
        assert result.status is DimensionStatus.DEGRADED
        assert any("样本" in item for item in result.degraded)

    def test_config_group_set(self, synthetic_bars):
        result = TechnicalDimension().analyze(_ctx(synthetic_bars, {"group_set": "第2组"}))
        assert result.readings["group_set"] == "第2组"
        for level in ("分型", "笔", "段", "势"):
            item = result.readings["levels"][level]
            assert item["p"] in (2, 8, 32, 128)

    def test_all_three_groups_always_computed(self, synthetic_bars):
        result = TechnicalDimension().analyze(_ctx(synthetic_bars))
        groups = result.readings["groups"]
        assert list(groups) == ["第1组", "第2组", "第3组"]
        assert groups["第1组"]["label"] == "第1组（默认/标准组）"
        assert groups["第2组"]["label"] == "第2组（2倍组）"
        assert groups["第3组"]["label"] == "第3组（4倍组）"
        for group, payload in groups.items():
            assert payload["group_set"] == group
            assert set(payload["levels"]) == {"分型", "笔", "段", "势"}
            assert "strength" in payload and "status" in payload

    @pytest.mark.parametrize("alias", ["默认组", "标准组"])
    def test_group_alias_first(self, synthetic_bars, alias):
        result = TechnicalDimension().analyze(_ctx(synthetic_bars, {"group_set": alias}))
        assert result.readings["group_set"] == "第1组"

    @pytest.mark.parametrize("alias", ["2倍组", "两倍组"])
    def test_group_alias_second(self, synthetic_bars, alias):
        result = TechnicalDimension().analyze(_ctx(synthetic_bars, {"group_set": alias}))
        assert result.readings["group_set"] == "第2组"

    @pytest.mark.parametrize("alias", ["4倍组", "四倍组"])
    def test_group_alias_third(self, synthetic_bars, alias):
        result = TechnicalDimension().analyze(_ctx(synthetic_bars, {"group_set": alias}))
        assert result.readings["group_set"] == "第3组"

    def test_invalid_group_set_degrades_without_crash(self, synthetic_bars):
        """坏参数不抛到上层：维度自己转成 ERROR 结果并写明原因（fail-soft）。"""
        result = TechnicalDimension().analyze(_ctx(synthetic_bars, {"group_set": "第9组"}))
        assert result.status is DimensionStatus.ERROR
        assert any("均线组" in item for item in result.degraded)


class TestPlannedDimensions:
    @pytest.mark.parametrize(
        "cls,capability",
        [
            (FundamentalDimension, Capability.FUNDAMENTALS),
            (FundDimension, Capability.FUND_PROFILE),
            (CapitalDimension, Capability.CAPITAL_FLOWS),
        ],
    )
    def test_planned_returns_unsupported(self, synthetic_bars, cls, capability):
        dimension = cls()
        assert dimension.dimension_id
        assert capability in dimension.required_capabilities
        result = dimension.analyze(_ctx(synthetic_bars))
        assert result.status is DimensionStatus.UNSUPPORTED
        assert result.degraded  # 必须显式说明“未实现”
        assert any("尚未实现" in item or "planned" in item for item in result.degraded + result.evidence)

    def test_planned_manifest(self):
        manifest = FundamentalDimension().manifest()
        assert manifest["status"] == "planned"
        assert manifest["required_capabilities"] == ["fundamentals"]


class TestRegistryIntegration:
    def test_register_builtins_idempotent(self):
        first = register_builtins()
        second = register_builtins()
        assert second == []
        for cls in BUILTIN_DIMENSIONS:
            assert cls().dimension_id in DIMENSIONS
        statuses = {key: DIMENSIONS.describe(key).get("status") for key in DIMENSIONS.keys()}
        assert statuses["technical"] == "available"
        assert statuses["fundamental"] == "planned"
        assert statuses["fund"] == "planned"
        assert statuses["capital"] == "planned"
