"""评分层测试：权重归一、覆盖不足、因子截面分位、并列排序稳定性（全部离线）。"""
from __future__ import annotations

import pytest

from tas.contracts import (
    Candidate,
    DimensionResult,
    DimensionStatus,
    Instrument,
    InstrumentKind,
    Market,
    SpecError,
)
from tas.contracts.registry import Registry
from tas.factors.base import Factor
from tas.screening.scoring import COVERAGE_RULE_ID, score_candidates
from tas.screening.spec import (
    DataSpec,
    DimensionSpec,
    ScoringSpec,
    SelectionSpec,
    SelectSpec,
    UniverseSpec,
)


# ---------------------------------------------------------------------------
# 伪造规格 / 候选 / 因子
# ---------------------------------------------------------------------------
def make_spec(
    *,
    dimension_weights: dict | None = None,
    factor_weights: dict | None = None,
    min_coverage: float = 0.0,
    enabled: tuple = ("technical",),
    top_n: int = 20,
) -> SelectionSpec:
    weights = dict(dimension_weights or {})
    dimension_ids = sorted(set(enabled) | set(weights))
    dimensions = {
        dimension_id: DimensionSpec(
            dimension_id=dimension_id, enabled=dimension_id in enabled, config={}
        )
        for dimension_id in dimension_ids
    }
    return SelectionSpec(
        spec_id="scoring-test",
        spec_version=1,
        status="draft",
        description="",
        universe=UniverseSpec(path="spec/universe/x.json"),
        data=DataSpec(),
        dimensions=dimensions,
        filters=(),
        scoring=ScoringSpec(
            dimension_weights=weights,
            factor_weights=dict(factor_weights or {}),
            min_dimension_coverage=min_coverage,
        ),
        select=SelectSpec(top_n=top_n),
        source_path="spec/selection/scoring_test.json",
        spec_root=".",
    )


def make_candidate(
    symbol: str,
    scores: dict,
    *,
    statuses: dict | None = None,
    rejected_by=None,
    meta: dict | None = None,
) -> Candidate:
    statuses = statuses or {}
    dimensions = {
        dimension_id: DimensionResult(
            dimension=dimension_id,
            version="1.0.0",
            status=statuses.get(dimension_id, DimensionStatus.OK),
            score=score,
        )
        for dimension_id, score in scores.items()
    }
    return Candidate(
        instrument=Instrument(symbol, Market.CN, InstrumentKind.STOCK, symbol),
        dimensions=dimensions,
        rejected_by=list(rejected_by or []),
        meta=dict(meta or {}),
    )


class RawFactor(Factor):
    """直接读 ``candidate.meta["raw"]`` 的测试因子。"""

    factor_id = "test.raw"
    dimension = "technical"
    direction = 1
    description = "测试因子"

    def compute(self, candidate: Candidate):
        return candidate.meta.get("raw")


class RawDownFactor(RawFactor):
    factor_id = "test.raw_down"
    direction = -1


class BoomFactor(Factor):
    factor_id = "test.boom"
    dimension = "technical"
    direction = 1
    description = "总是抛异常的测试因子"

    def compute(self, candidate: Candidate):  # noqa: ARG002
        raise RuntimeError("因子坏了")


def factor_registry(*factors) -> Registry:
    registry = Registry("factors")
    for factor in factors:
        registry.register(factor.factor_id, factor)
    return registry


def by_key(result):
    return {candidate.instrument.key: candidate for candidate in result}


# ---------------------------------------------------------------------------
# 维度分
# ---------------------------------------------------------------------------
class TestDimensionScoring:
    def test_single_dimension_scores_and_ranks(self):
        spec = make_spec(dimension_weights={"technical": 1.0})
        result = score_candidates(
            [make_candidate("sh600519", {"technical": 60.0}), make_candidate("sz000858", {"technical": 80.0})],
            spec,
        )
        candidates = by_key(result)
        assert candidates["cn:sh600519"].score == pytest.approx(60.0)
        assert candidates["cn:sz000858"].score == pytest.approx(80.0)
        assert candidates["cn:sz000858"].rank == 1
        assert candidates["cn:sh600519"].rank == 2
        assert result[0].instrument.symbol == "sz000858"

    def test_weighted_dimensions(self):
        spec = make_spec(
            dimension_weights={"technical": 0.6, "fundamental": 0.4},
            enabled=("technical", "fundamental"),
        )
        candidates = [
            make_candidate("sh600519", {"technical": 80.0, "fundamental": 40.0}),
            make_candidate("sz000858", {"technical": 60.0, "fundamental": 90.0}),
        ]
        result = by_key(score_candidates(candidates, spec))
        assert result["cn:sh600519"].score == pytest.approx(64.0)
        assert result["cn:sz000858"].score == pytest.approx(72.0)
        assert result["cn:sz000858"].rank == 1

    def test_dimension_score_clamped(self):
        spec = make_spec(dimension_weights={"technical": 1.0})
        candidate = make_candidate("sh600519", {"technical": 250.0})
        result = score_candidates([candidate], spec)
        assert result[0].score == pytest.approx(100.0)

    def test_unsupported_dimension_does_not_count(self):
        spec = make_spec(dimension_weights={"technical": 1.0})
        candidate = make_candidate(
            "sh600519", {"technical": 80.0}, statuses={"technical": DimensionStatus.UNSUPPORTED}
        )
        result = score_candidates([candidate], spec)
        assert result[0].score is None
        assert result[0].rank is None


class TestCoverage:
    def test_coverage_boundary_passes(self):
        spec = make_spec(
            dimension_weights={"technical": 1.0, "fundamental": 1.0},
            enabled=("technical", "fundamental"),
            min_coverage=0.5,
        )
        candidate = make_candidate("sh600519", {"technical": 80.0})
        result = score_candidates([candidate], spec)
        assert result[0].score == pytest.approx(80.0)  # 缺失维度按权重重归一
        assert COVERAGE_RULE_ID not in result[0].rejected_by
        assert result[0].meta["scoring"]["dimension_coverage"] == pytest.approx(0.5)

    def test_coverage_insufficient_rejected(self):
        spec = make_spec(
            dimension_weights={"technical": 1.0, "fundamental": 1.0},
            enabled=("technical", "fundamental"),
            min_coverage=0.75,
        )
        candidate = make_candidate("sh600519", {"technical": 80.0})
        result = score_candidates([candidate], spec)
        assert result[0].score is None
        assert result[0].rank is None
        assert result[0].rejected_by == [COVERAGE_RULE_ID]
        assert "维度覆盖不足" in result[0].meta["filter_reasons"][COVERAGE_RULE_ID]

    def test_no_dimension_weight_no_coverage_gate(self):
        # 只有因子权重时，启用维度权重为 0 → 不做维度覆盖门槛
        spec = make_spec(dimension_weights={"technical": 0.0}, factor_weights={"test.raw": 1.0})
        registry = factor_registry(RawFactor())
        candidates = [make_candidate(symbol, {"technical": 80.0}, meta={"raw": number}) for symbol, number in
                      (("sh600519", 1.0), ("sz000858", 2.0), ("sz000001", 3.0))]
        result = score_candidates(candidates, spec, factor_registry=registry)
        assert all(candidate.rejected_by == [] for candidate in result)


# ---------------------------------------------------------------------------
# 因子分位
# ---------------------------------------------------------------------------
class TestFactorScoring:
    def test_factor_percentiles(self):
        spec = make_spec(dimension_weights={"technical": 0.0}, factor_weights={"test.raw": 1.0})
        registry = factor_registry(RawFactor())
        candidates = [
            make_candidate("sh600519", {"technical": 50.0}, meta={"raw": 1.0}),
            make_candidate("sz000858", {"technical": 50.0}, meta={"raw": 2.0}),
            make_candidate("sz000001", {"technical": 50.0}, meta={"raw": 3.0}),
        ]
        result = by_key(score_candidates(candidates, spec, factor_registry=registry))
        assert result["cn:sh600519"].score == pytest.approx(0.0)
        assert result["cn:sz000858"].score == pytest.approx(50.0)
        assert result["cn:sz000001"].score == pytest.approx(100.0)
        assert result["cn:sh600519"].factors["test.raw"] == pytest.approx(0.0)
        assert result["cn:sz000001"].factors["test.raw"] == pytest.approx(1.0)

    def test_factor_direction_reversed(self):
        spec = make_spec(dimension_weights={"technical": 0.0}, factor_weights={"test.raw_down": 1.0})
        registry = factor_registry(RawDownFactor())
        candidates = [
            make_candidate("sh600519", {"technical": 50.0}, meta={"raw": 1.0}),
            make_candidate("sz000858", {"technical": 50.0}, meta={"raw": 2.0}),
            make_candidate("sz000001", {"technical": 50.0}, meta={"raw": 3.0}),
        ]
        result = by_key(score_candidates(candidates, spec, factor_registry=registry))
        assert result["cn:sh600519"].score == pytest.approx(100.0)
        assert result["cn:sz000001"].score == pytest.approx(0.0)

    def test_dimension_and_factor_combined(self):
        spec = make_spec(
            dimension_weights={"technical": 1.0},
            factor_weights={"test.raw": 1.0},
        )
        registry = factor_registry(RawFactor())
        candidates = [
            make_candidate("sh600519", {"technical": 80.0}, meta={"raw": 3.0}),
            make_candidate("sz000858", {"technical": 60.0}, meta={"raw": 1.0}),
            make_candidate("sz000001", {"technical": 70.0}, meta={"raw": 2.0}),
        ]
        result = by_key(score_candidates(candidates, spec, factor_registry=registry))
        assert result["cn:sh600519"].score == pytest.approx(90.0)  # (80 + 100) / 2
        assert result["cn:sz000858"].score == pytest.approx(30.0)  # (60 + 0) / 2
        assert result["cn:sz000001"].score == pytest.approx(60.0)  # (70 + 50) / 2

    def test_insufficient_factor_samples_all_missing(self):
        spec = make_spec(dimension_weights={"technical": 0.0}, factor_weights={"test.raw": 1.0})
        registry = factor_registry(RawFactor())
        candidates = [
            make_candidate("sh600519", {"technical": 80.0}, meta={"raw": 1.0}),
            make_candidate("sz000858", {"technical": 60.0}, meta={"raw": 2.0}),
        ]
        result = score_candidates(candidates, spec, factor_registry=registry)
        assert [candidate.score for candidate in result] == [None, None]

    def test_missing_factor_value_renormalizes(self):
        spec = make_spec(dimension_weights={"technical": 1.0}, factor_weights={"test.raw": 1.0})
        registry = factor_registry(RawFactor())
        candidates = [
            make_candidate("sh600519", {"technical": 90.0}, meta={"raw": 1.0}),
            make_candidate("sz000858", {"technical": 80.0}, meta={"raw": 2.0}),
            make_candidate("sz000001", {"technical": 70.0}, meta={"raw": 3.0}),
            make_candidate("sh601318", {"technical": 60.0}, meta={"raw": None}),
        ]
        result = by_key(score_candidates(candidates, spec, factor_registry=registry))
        # 缺失因子值的候选只按维度分（因子权重不计入分母）
        assert result["cn:sh601318"].score == pytest.approx(60.0)
        assert "test.raw" not in result["cn:sh601318"].factors

    def test_factor_exception_is_missing(self):
        spec = make_spec(dimension_weights={"technical": 1.0}, factor_weights={"test.boom": 1.0})
        registry = factor_registry(BoomFactor())
        candidate = make_candidate("sh600519", {"technical": 80.0})
        result = score_candidates([candidate], spec, factor_registry=registry)
        assert result[0].score == pytest.approx(80.0)
        assert result[0].meta["factor_errors"]
        assert "test.boom" in result[0].meta["factor_errors"][0]

    def test_unknown_factor_raises(self):
        spec = make_spec(dimension_weights={"technical": 1.0}, factor_weights={"test.not_registered": 0.5})
        with pytest.raises(SpecError) as info:
            score_candidates([make_candidate("sh600519", {"technical": 80.0})], spec, factor_registry=Registry("factors"))
        assert "test.not_registered" in str(info.value)
        assert "已注册因子" in str(info.value)


# ---------------------------------------------------------------------------
# 排序与边界
# ---------------------------------------------------------------------------
class TestOrdering:
    def test_tie_break_by_instrument_key(self):
        spec = make_spec(dimension_weights={"technical": 1.0})
        candidates = [
            make_candidate("sz000858", {"technical": 80.0}),
            make_candidate("sh600519", {"technical": 80.0}),
            make_candidate("sh601318", {"technical": 80.0}),
        ]
        result = score_candidates(candidates, spec)
        keys = [candidate.instrument.key for candidate in result]
        assert keys == sorted(keys)
        assert [candidate.rank for candidate in result] == [1, 2, 3]

    def test_none_scores_last(self):
        spec = make_spec(dimension_weights={"technical": 1.0}, min_coverage=1.0,
                         enabled=("technical",))
        good = make_candidate("sh600519", {"technical": 80.0})
        spec2 = make_spec(
            dimension_weights={"technical": 1.0, "fundamental": 1.0},
            enabled=("technical", "fundamental"),
            min_coverage=1.0,
        )
        partial = make_candidate("sz000858", {"technical": 80.0})
        result = score_candidates([good, partial], spec2)
        assert result[0] is good
        assert result[-1] is partial
        assert partial.rank is None
        assert partial.rejected_by == [COVERAGE_RULE_ID]

    def test_deterministic_repeat(self):
        spec = make_spec(dimension_weights={"technical": 1.0})
        candidates = [
            make_candidate("sh601318", {"technical": 75.0}),
            make_candidate("sh600519", {"technical": 75.0}),
            make_candidate("sz000858", {"technical": 90.0}),
        ]
        first = [(c.instrument.key, c.score, c.rank) for c in score_candidates(candidates, spec)]
        second = [(c.instrument.key, c.score, c.rank) for c in score_candidates(candidates, spec)]
        assert first == second

    def test_rejected_candidates_untouched(self):
        spec = make_spec(dimension_weights={"technical": 1.0})
        rejected = make_candidate("sh600519", {"technical": 99.0}, rejected_by=["data.error"])
        good = make_candidate("sz000858", {"technical": 50.0})
        result = score_candidates([rejected, good], spec)
        assert rejected.score is None and rejected.rank is None and rejected.factors == {}
        assert result[0] is good

    def test_no_components_score_none(self):
        spec = make_spec(dimension_weights={"technical": 0.0})
        candidate = make_candidate("sh600519", {"technical": 80.0})
        result = score_candidates([candidate], spec)
        assert result[0].score is None
        assert result[0].rank is None
        assert result[0].rejected_by == []

    def test_missing_enabled_weight_raises(self):
        spec = make_spec(dimension_weights={"fundamental": 1.0}, enabled=("technical", "fundamental"))
        with pytest.raises(SpecError) as info:
            score_candidates([make_candidate("sh600519", {"technical": 80.0})], spec)
        assert "缺少权重" in str(info.value)

    def test_negative_factor_weight_raises(self):
        spec = make_spec(dimension_weights={"technical": 1.0}, factor_weights={"test.raw": -1.0})
        with pytest.raises(SpecError):
            score_candidates([make_candidate("sh600519", {"technical": 80.0})], spec)
