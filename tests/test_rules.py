"""选股规则测试：每条内置规则的通过/不通过/边界、参数校验与幂等注册（全部离线）。"""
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
from tas.screening.rules import (
    BUILTIN_RULE_IDS,
    BarsMinBarsRule,
    BarsRecencyRule,
    PriceMinRule,
    Rule,
    RuleOutcome,
    TechnicalLevelDirectionRule,
    TechnicalResonanceRule,
    TechnicalStrengthStateRule,
    builtin_rules,
    register_builtin_rules,
)


# ---------------------------------------------------------------------------
# 伪造候选
# ---------------------------------------------------------------------------
def make_candidate(meta: dict | None = None, readings: dict | None = None, *, symbol: str = "sh600519") -> Candidate:
    dimensions = {}
    if readings is not None:
        dimensions["technical"] = DimensionResult(
            dimension="technical",
            version="1.0.0",
            status=DimensionStatus.OK,
            score=70.0,
            readings=dict(readings),
        )
    return Candidate(
        instrument=Instrument(symbol, Market.CN, InstrumentKind.STOCK, "测试标的"),
        dimensions=dimensions,
        meta=dict(meta or {}),
    )


def full_meta(**overrides) -> dict:
    meta = {
        "bars": 1500,
        "first_date": "2020-01-02",
        "last_date": "2026-11-12",
        "close": 12.34,
        "source": "test",
        "adjust": "qfq",
        "as_of": "2026-11-13",
        "data_synthetic": False,
        "dimension_status": {"technical": "ok"},
        "filter_reasons": {},
    }
    meta.update(overrides)
    return meta


def readings_with(
    *,
    level_directions: dict | None = None,
    strength_resonance: str = "四项同向",
    resonance_dir: int = 1,
    states: dict | None = None,
) -> dict:
    level_directions = level_directions or {"分型": 1, "笔": 1, "段": 1, "势": 1}
    states = states or {"分型": "—", "笔": "—", "段": "强", "势": "弱"}
    levels = {
        level: {"direction": direction, "perm": "F>M>S", "valid": direction != 0}
        for level, direction in level_directions.items()
    }
    strength_levels = {
        level: {"direction": level_directions.get(level, 0), "state": state, "momentum": "持平", "flags": []}
        for level, state in states.items()
    }
    return {
        "levels": levels,
        "strength": {
            "levels": strength_levels,
            "resonance": strength_resonance,
            "resonance_dir": resonance_dir,
            "alignment_with_shi": 3,
        },
    }


# ---------------------------------------------------------------------------
# bars.min_bars
# ---------------------------------------------------------------------------
class TestBarsMinBarsRule:
    rule = BarsMinBarsRule()

    def test_pass_when_enough_bars(self):
        assert self.rule.evaluate(make_candidate(full_meta()), {"min_bars": 300}).passed is True

    def test_boundary_equal_passes(self):
        assert self.rule.evaluate(make_candidate(full_meta(bars=300)), {"min_bars": 300}).passed is True

    def test_fail_when_too_few(self):
        outcome = self.rule.evaluate(make_candidate(full_meta(bars=299)), {"min_bars": 300})
        assert outcome.passed is False
        assert "299" in outcome.reason and "300" in outcome.reason

    def test_missing_bars_fails(self):
        outcome = self.rule.evaluate(make_candidate(full_meta(bars=None)), {"min_bars": 300})
        assert outcome.passed is False
        assert "缺少行情根数" in outcome.reason

    @pytest.mark.parametrize("params", [{}, {"min_bars": "300"}, {"min_bars": 0}, {"min_bars": -1}])
    def test_invalid_params(self, params):
        with pytest.raises(SpecError):
            self.rule.evaluate(make_candidate(full_meta()), params)

    def test_does_not_mutate_candidate(self):
        candidate = make_candidate(full_meta(bars=10))
        self.rule.evaluate(candidate, {"min_bars": 300})
        assert candidate.rejected_by == []
        assert candidate.meta["filter_reasons"] == {}


# ---------------------------------------------------------------------------
# bars.recency
# ---------------------------------------------------------------------------
class TestBarsRecencyRule:
    rule = BarsRecencyRule()

    def test_pass_recent(self):
        assert self.rule.evaluate(make_candidate(full_meta()), {"max_stale_days": 10}).passed is True

    def test_boundary_equal_passes(self):
        meta = full_meta(last_date="2026-11-03")
        assert self.rule.evaluate(make_candidate(meta), {"max_stale_days": 10}).passed is True

    def test_fail_stale(self):
        meta = full_meta(last_date="2026-10-01")
        outcome = self.rule.evaluate(make_candidate(meta), {"max_stale_days": 10})
        assert outcome.passed is False
        assert "未更新" in outcome.reason

    def test_skip_when_as_of_empty(self):
        meta = full_meta(as_of="", last_date="2020-01-01")
        assert self.rule.evaluate(make_candidate(meta), {"max_stale_days": 1}).passed is True

    def test_fail_future_data(self):
        meta = full_meta(last_date="2026-11-20")
        outcome = self.rule.evaluate(make_candidate(meta), {"max_stale_days": 10})
        assert outcome.passed is False
        assert "未来数据" in outcome.reason

    def test_fail_missing_last_date(self):
        meta = full_meta(last_date="")
        outcome = self.rule.evaluate(make_candidate(meta), {"max_stale_days": 10})
        assert outcome.passed is False
        assert "last_date" in outcome.reason

    def test_invalid_as_of_format(self):
        meta = full_meta(as_of="2026/11/13")
        outcome = self.rule.evaluate(make_candidate(meta), {"max_stale_days": 10})
        assert outcome.passed is False
        assert "格式非法" in outcome.reason

    def test_invalid_params(self):
        with pytest.raises(SpecError):
            self.rule.evaluate(make_candidate(full_meta()), {})


# ---------------------------------------------------------------------------
# price.min
# ---------------------------------------------------------------------------
class TestPriceMinRule:
    rule = PriceMinRule()

    def test_pass_and_boundary(self):
        assert self.rule.evaluate(make_candidate(full_meta(close=10.0)), {"min_price": 2.0}).passed is True
        assert self.rule.evaluate(make_candidate(full_meta(close=2.0)), {"min_price": 2.0}).passed is True

    def test_fail(self):
        outcome = self.rule.evaluate(make_candidate(full_meta(close=1.5)), {"min_price": 2.0})
        assert outcome.passed is False
        assert "1.50" in outcome.reason and "2.00" in outcome.reason

    def test_missing_close(self):
        outcome = self.rule.evaluate(make_candidate(full_meta(close=None)), {"min_price": 2.0})
        assert outcome.passed is False
        assert "缺少收盘价" in outcome.reason

    def test_invalid_params(self):
        with pytest.raises(SpecError):
            self.rule.evaluate(make_candidate(full_meta()), {"min_price": -1})


# ---------------------------------------------------------------------------
# technical.resonance
# ---------------------------------------------------------------------------
class TestTechnicalResonanceRule:
    rule = TechnicalResonanceRule()

    def test_pass_direction_up(self):
        candidate = make_candidate(full_meta(), readings_with(resonance_dir=1))
        assert self.rule.evaluate(candidate, {"direction": 1}).passed is True

    def test_pass_direction_down(self):
        candidate = make_candidate(
            full_meta(),
            readings_with(level_directions={"分型": -1, "笔": -1, "段": -1, "势": -1}, resonance_dir=-1),
        )
        assert self.rule.evaluate(candidate, {"direction": -1}).passed is True

    def test_fail_direction_mismatch(self):
        candidate = make_candidate(full_meta(), readings_with(resonance_dir=1))
        outcome = self.rule.evaluate(candidate, {"direction": -1})
        assert outcome.passed is False
        assert "未形成" in outcome.reason

    def test_fail_not_resonant(self):
        candidate = make_candidate(full_meta(), readings_with(strength_resonance="分歧", resonance_dir=0))
        assert self.rule.evaluate(candidate, {"direction": 1}).passed is False

    def test_missing_readings_fails(self):
        outcome = self.rule.evaluate(make_candidate(full_meta()), {"direction": 1})
        assert outcome.passed is False
        assert "缺少" in outcome.reason

    @pytest.mark.parametrize("params", [{}, {"direction": 0}, {"direction": 2}])
    def test_invalid_params(self, params):
        with pytest.raises(SpecError):
            self.rule.evaluate(make_candidate(full_meta(), readings_with()), params)


# ---------------------------------------------------------------------------
# technical.level_direction
# ---------------------------------------------------------------------------
class TestTechnicalLevelDirectionRule:
    rule = TechnicalLevelDirectionRule()

    def test_pass(self):
        candidate = make_candidate(full_meta(), readings_with())
        assert self.rule.evaluate(candidate, {"level": "势", "direction": 1}).passed is True

    def test_fail_mismatch(self):
        candidate = make_candidate(full_meta(), readings_with(level_directions={"分型": 1, "笔": 1, "段": 1, "势": -1}))
        outcome = self.rule.evaluate(candidate, {"level": "势", "direction": 1})
        assert outcome.passed is False
        assert "势" in outcome.reason and "向下" in outcome.reason

    def test_missing_level(self):
        candidate = make_candidate(full_meta(), readings_with(level_directions={"势": 1}))
        outcome = self.rule.evaluate(candidate, {"level": "笔", "direction": 1})
        assert outcome.passed is False
        assert "笔" in outcome.reason

    @pytest.mark.parametrize("params", [{"level": "周线", "direction": 1}, {"level": "势", "direction": 0}])
    def test_invalid_params(self, params):
        with pytest.raises(SpecError):
            self.rule.evaluate(make_candidate(full_meta(), readings_with()), params)


# ---------------------------------------------------------------------------
# technical.strength_state
# ---------------------------------------------------------------------------
class TestTechnicalStrengthStateRule:
    rule = TechnicalStrengthStateRule()

    def test_pass_when_stronger_or_equal(self):
        candidate = make_candidate(full_meta(), readings_with(states={"势": "强"}))
        assert self.rule.evaluate(candidate, {"level": "势", "min_state": "中"}).passed is True
        assert self.rule.evaluate(candidate, {"level": "势", "min_state": "强"}).passed is True

    def test_fail_when_weaker(self):
        candidate = make_candidate(full_meta(), readings_with(states={"势": "弱"}))
        outcome = self.rule.evaluate(candidate, {"level": "势", "min_state": "中"})
        assert outcome.passed is False
        assert "弱" in outcome.reason and "中" in outcome.reason

    def test_fail_when_state_missing(self):
        candidate = make_candidate(full_meta(), readings_with(states={"势": "—"}))
        outcome = self.rule.evaluate(candidate, {"level": "势", "min_state": "弱"})
        assert outcome.passed is False
        assert "缺少可比状态" in outcome.reason

    def test_missing_strength_reading(self):
        outcome = self.rule.evaluate(make_candidate(full_meta()), {"level": "势", "min_state": "中"})
        assert outcome.passed is False
        assert "缺少" in outcome.reason

    def test_custom_state_order(self):
        candidate = make_candidate(full_meta(), readings_with(states={"段": "中"}))
        params = {"level": "段", "min_state": "中", "state_order": ["强", "中", "弱"]}
        assert self.rule.evaluate(candidate, params).passed is True

    @pytest.mark.parametrize(
        "params",
        [
            {"level": "势"},
            {"level": "势", "min_state": "不清楚"},
            {"level": "日线", "min_state": "中"},
            {"level": "势", "min_state": "中", "state_order": []},
        ],
    )
    def test_invalid_params(self, params):
        with pytest.raises(SpecError):
            self.rule.evaluate(make_candidate(full_meta(), readings_with()), params)


# ---------------------------------------------------------------------------
# 规则协议与注册
# ---------------------------------------------------------------------------
class TestRuleProtocol:
    def test_rule_subclass_requires_rule_id(self):
        with pytest.raises(TypeError):

            class NoId(Rule):
                def evaluate(self, candidate, params):  # noqa: ARG002
                    return RuleOutcome(True)

    def test_outcome_as_dict(self):
        assert RuleOutcome(False, "原因").as_dict() == {"passed": False, "reason": "原因"}

    def test_manifest(self):
        manifest = BarsMinBarsRule().manifest()
        assert manifest["rule_id"] == "bars.min_bars"
        assert manifest["version"] == "1.0.0"
        assert manifest["description"]

    def test_register_builtin_rules_idempotent(self):
        registry = Registry("rules")
        added = register_builtin_rules(registry)
        assert added == list(BUILTIN_RULE_IDS)
        assert len(registry) == len(BUILTIN_RULE_IDS)
        assert register_builtin_rules(registry) == []
        assert len(builtin_rules()) == len(BUILTIN_RULE_IDS)
