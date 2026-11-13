"""因子层测试：截面归一化 + 内置技术面因子（伪造 Candidate，全部离线）。"""
from __future__ import annotations

import math

import pytest

from tas.contracts import (
    Candidate,
    DimensionResult,
    DimensionStatus,
    Instrument,
    InstrumentKind,
    Market,
)
from tas.contracts.registry import Registry
from tas.factors import (
    BUILTIN_FACTOR_IDS,
    Factor,
    cross_sectional,
    percentile_rank,
    winsorize,
)
from tas.factors.builtin import register_builtin_factors
from tas.factors.technical import (
    BarsSinceFlipShiFactor,
    BullAlignmentFactor,
    MomentumFactor,
    PowerRatioSameFactor,
    PowerRatioShiFactor,
    ShiDirectionFactor,
    TechnicalResonanceFactor,
)


# ---------------------------------------------------------------------------
# 伪造数据
# ---------------------------------------------------------------------------
def _level(direction: int, perm: str, bars_since_flip: int = 3) -> dict:
    return {
        "level": "—",
        "direction": direction,
        "perm": perm,
        "state": "—",
        "window": bars_since_flip,
        "bars_since_flip": bars_since_flip,
        "valid": direction != 0,
    }


def _strength_reading(ratio, momentum: str, state: str, flags=None) -> dict:
    return {
        "ratio_prev_same": ratio,
        "ratio_prev_opposite": None,
        "momentum": momentum,
        "state": state,
        "flags": list(flags or ()),
    }


def make_readings(
    *,
    directions: dict | None = None,
    perms: dict | None = None,
    segment_ratio=1.3,
    shi_ratio=0.7,
    segment_momentum="增强",
    shi_momentum="衰减",
    with_shi: int | None = 4,
) -> dict:
    directions = directions or {"分型": 1, "笔": 1, "段": 1, "势": 1}
    perms = perms or {level: "F>M>S" for level in ("分型", "笔", "段", "势")}
    levels = {
        level: _level(directions[level], perms[level], bars_since_flip=3 + index)
        for index, level in enumerate(("分型", "笔", "段", "势"))
    }
    strength = {
        "levels": {
            "分型": _strength_reading(None, "持平", "—"),
            "笔": _strength_reading(None, "持平", "—"),
            "段": _strength_reading(segment_ratio, segment_momentum, "强", ["力度增强"]),
            "势": _strength_reading(shi_ratio, shi_momentum, "弱", ["同向力度衰减"]),
        },
        "resonance": "四项同向",
        "resonance_dir": 1,
        "alignment_with_shi": 4,
        "spec_version": "1",
    }
    alignment = {"with_shi": with_shi, "all_up": True, "all_down": False} if with_shi is not None else {}
    return {"levels": levels, "strength": strength, "alignment": alignment}


def make_candidate(
    readings: dict | None = None,
    *,
    dim_factors: dict | None = None,
    status: DimensionStatus = DimensionStatus.OK,
    symbol: str = "sh600519",
    with_dimension: bool = True,
) -> Candidate:
    dimensions = {}
    if with_dimension:
        dimensions["technical"] = DimensionResult(
            dimension="technical",
            version="1.0.0",
            status=status,
            score=70.0,
            factors=dict(dim_factors or {}),
            readings=dict(readings or {}),
        )
    return Candidate(instrument=Instrument(symbol, Market.CN, InstrumentKind.STOCK, symbol), dimensions=dimensions)


# ---------------------------------------------------------------------------
# 归一化
# ---------------------------------------------------------------------------
class TestPercentileRank:
    def test_ties_use_average_rank(self):
        result = percentile_rank({"a": 1.0, "b": 2.0, "c": 2.0, "d": 4.0})
        assert result == {"a": 0.0, "b": 0.5, "c": 0.5, "d": 1.0}

    def test_direction_reverse(self):
        result = percentile_rank({"a": 1.0, "b": 2.0, "c": 3.0}, higher_is_better=False)
        assert result == {"a": 1.0, "b": 0.5, "c": 0.0}

    def test_less_than_three_samples_all_none(self):
        assert percentile_rank({"a": 1.0, "b": 2.0}) == {"a": None, "b": None}
        assert percentile_rank({"a": 1.0, "b": None, "c": 2.0}) == {"a": None, "b": None, "c": None}
        assert percentile_rank({}) == {}

    def test_invalid_values_are_missing(self):
        result = percentile_rank({"a": 1.0, "b": math.nan, "c": math.inf, "d": None, "e": 2.0, "f": 3.0})
        assert result["a"] == 0.0
        assert result["e"] == 0.5
        assert result["f"] == 1.0
        assert result["b"] is None and result["c"] is None and result["d"] is None

    def test_all_equal_values_share_middle(self):
        result = percentile_rank({"a": 5, "b": 5, "c": 5})
        assert result == {"a": 0.5, "b": 0.5, "c": 0.5}

    def test_deterministic(self):
        values = {"b": 2.0, "a": 1.0, "d": 4.0, "c": 2.0}
        first = percentile_rank(values)
        second = percentile_rank(dict(reversed(list(values.items()))))
        assert first == second


class TestWinsorize:
    def test_clamps_outliers(self):
        result = winsorize({"a": 1.0, "b": 2.0, "c": 3.0, "d": 100.0})
        assert result["a"] > 1.0
        assert result["d"] < 100.0
        assert result["b"] == 2.0 and result["c"] == 3.0
        assert list(result) == ["a", "b", "c", "d"]

    def test_no_change_for_uniform(self):
        result = winsorize({"a": 5.0, "b": 5.0, "c": 5.0})
        assert result == {"a": 5.0, "b": 5.0, "c": 5.0}

    def test_empty_and_non_finite(self):
        assert winsorize({}) == {}
        nan = float("nan")
        result = winsorize({"a": nan, "b": 1.0, "c": 2.0, "d": 3.0})
        assert math.isnan(result["a"])
        assert result["b"] <= result["d"]

    def test_invalid_bounds(self):
        with pytest.raises(ValueError):
            winsorize({"a": 1.0}, lower=0.9, upper=0.1)


class TestCrossSectional:
    def test_direction_minus_one(self):
        result = cross_sectional({"a": 1.0, "b": 2.0, "c": 3.0}, direction=-1)
        assert result == {"a": 1.0, "b": 0.5, "c": 0.0}

    def test_direction_zero_treated_higher_better(self):
        result = cross_sectional({"a": 1.0, "b": 2.0, "c": 3.0}, direction=0)
        assert result == {"a": 0.0, "b": 0.5, "c": 1.0}

    def test_unknown_method(self):
        with pytest.raises(ValueError):
            cross_sectional({"a": 1.0}, method="zscore")

    def test_invalid_direction(self):
        with pytest.raises(ValueError):
            cross_sectional({"a": 1.0}, direction=2)


# ---------------------------------------------------------------------------
# 内置因子
# ---------------------------------------------------------------------------
class TestTechnicalFactors:
    def test_all_factors(self):
        candidate = make_candidate(make_readings())
        assert TechnicalResonanceFactor().compute(candidate) == 4.0
        assert ShiDirectionFactor().compute(candidate) == 1.0
        assert PowerRatioSameFactor().compute(candidate) == pytest.approx(1.3)
        assert PowerRatioShiFactor().compute(candidate) == pytest.approx(0.7)
        # 段=增强(+1)，势=衰减(-1)，均值 0
        assert MomentumFactor().compute(candidate) == pytest.approx(0.0)
        assert BullAlignmentFactor().compute(candidate) == pytest.approx(1.0)
        assert BarsSinceFlipShiFactor().compute(candidate) == pytest.approx(6.0)

    def test_descriptive_factor_direction_is_zero(self):
        assert BarsSinceFlipShiFactor().direction == 0
        assert BarsSinceFlipShiFactor().factor_id == "technical.bars_since_flip_shi"

    def test_missing_dimension_returns_none(self):
        candidate = make_candidate(with_dimension=False)
        for factor in (
            TechnicalResonanceFactor(),
            ShiDirectionFactor(),
            PowerRatioSameFactor(),
            PowerRatioShiFactor(),
            MomentumFactor(),
            BullAlignmentFactor(),
            BarsSinceFlipShiFactor(),
        ):
            assert factor.compute(candidate) is None, factor.factor_id

    def test_unsupported_or_error_dimension_returns_none(self):
        for status in (DimensionStatus.UNSUPPORTED, DimensionStatus.ERROR):
            candidate = make_candidate(make_readings(), status=status)
            for factor in (
                TechnicalResonanceFactor(),
                ShiDirectionFactor(),
                PowerRatioSameFactor(),
                MomentumFactor(),
                BullAlignmentFactor(),
            ):
                assert factor.compute(candidate) is None, (status, factor.factor_id)

    def test_empty_readings_returns_none(self):
        candidate = make_candidate({})
        for factor in (
            TechnicalResonanceFactor(),
            ShiDirectionFactor(),
            PowerRatioSameFactor(),
            PowerRatioShiFactor(),
            MomentumFactor(),
            BullAlignmentFactor(),
            BarsSinceFlipShiFactor(),
        ):
            assert factor.compute(candidate) is None, factor.factor_id

    def test_resonance_counts_aligned_levels(self):
        readings = make_readings(directions={"分型": 1, "笔": -1, "段": 1, "势": 1}, with_shi=None)
        candidate = make_candidate(readings)
        assert TechnicalResonanceFactor().compute(candidate) == pytest.approx(3.0)
        readings = make_readings(directions={"分型": 0, "笔": 0, "段": 0, "势": 0}, with_shi=None)
        assert TechnicalResonanceFactor().compute(make_candidate(readings)) == pytest.approx(0.0)

    def test_shi_direction_negative(self):
        readings = make_readings(directions={"分型": -1, "笔": -1, "段": -1, "势": -1}, with_shi=4)
        assert ShiDirectionFactor().compute(make_candidate(readings)) == pytest.approx(-1.0)

    def test_momentum_average_and_partial(self):
        readings = make_readings(segment_momentum="增强", shi_momentum="增强")
        assert MomentumFactor().compute(make_candidate(readings)) == pytest.approx(1.0)
        readings = make_readings(segment_momentum="衰减", shi_momentum="持平")
        assert MomentumFactor().compute(make_candidate(readings)) == pytest.approx(-0.5)
        # 未知动量字符串不计入；两层都未知 → None
        readings = make_readings(segment_momentum="—", shi_momentum="—")
        assert MomentumFactor().compute(make_candidate(readings)) is None
        readings = make_readings(segment_momentum="增强", shi_momentum="—")
        assert MomentumFactor().compute(make_candidate(readings)) == pytest.approx(1.0)

    def test_bull_alignment_partial(self):
        perms = {"分型": "F>M>S", "笔": "F>M>S", "段": "M>F>S", "势": "F>S>M"}
        readings = make_readings(perms=perms)
        assert BullAlignmentFactor().compute(make_candidate(readings)) == pytest.approx(0.5)

    def test_power_ratio_missing_is_none(self):
        readings = make_readings(segment_ratio=None, shi_ratio=None)
        candidate = make_candidate(readings)
        assert PowerRatioSameFactor().compute(candidate) is None
        assert PowerRatioShiFactor().compute(candidate) is None

    def test_nan_reading_is_none(self):
        readings = make_readings(segment_ratio=math.nan)
        assert PowerRatioSameFactor().compute(make_candidate(readings)) is None

    def test_fallback_to_dimension_factors(self):
        candidate = make_candidate({}, dim_factors={"power_ratio_same": 1.4, "resonance": 3.0, "bull_alignment": 0.25})
        assert PowerRatioSameFactor().compute(candidate) == pytest.approx(1.4)
        assert TechnicalResonanceFactor().compute(candidate) == pytest.approx(3.0)
        assert BullAlignmentFactor().compute(candidate) == pytest.approx(0.25)
        # dim.factors["momentum"] 是 0–100 状态分，口径不同，不得当动量因子用
        candidate = make_candidate({}, dim_factors={"momentum": 87.5})
        assert MomentumFactor().compute(candidate) is None

    def test_bars_since_flip_fallback_window(self):
        readings = make_readings()
        readings["levels"]["势"] = {"direction": 1, "window": 9}
        assert BarsSinceFlipShiFactor().compute(make_candidate(readings)) == pytest.approx(9.0)

    def test_manifest(self):
        manifest = TechnicalResonanceFactor().manifest()
        assert manifest["factor_id"] == "technical.resonance"
        assert manifest["dimension"] == "technical"
        assert manifest["direction"] == 1
        assert manifest["version"] == "1.0.0"


class TestFactorProtocol:
    def test_factor_subclass_requires_ids(self):
        with pytest.raises(TypeError):

            class NoId(Factor):  # noqa: D401 - 测试类
                dimension = "technical"

                def compute(self, candidate):  # noqa: ARG002
                    return None

    def test_factor_subclass_rejects_bad_direction(self):
        with pytest.raises(TypeError):

            class BadDirection(Factor):
                factor_id = "test.bad"
                dimension = "technical"
                direction = 2

                def compute(self, candidate):  # noqa: ARG002
                    return None

    def test_register_builtin_factors_idempotent(self):
        registry = Registry("factors")
        added = register_builtin_factors(registry)
        assert added == list(BUILTIN_FACTOR_IDS)
        assert len(registry) == len(BUILTIN_FACTOR_IDS)
        assert register_builtin_factors(registry) == []
        assert registry.get("technical.resonance").direction == 1
