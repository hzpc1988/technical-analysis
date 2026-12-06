"""快速条件求值与完整维度同口径测试（离线）。"""
from __future__ import annotations

from tas.dimensions.base import DimensionContext
from tas.dimensions.technical import TechnicalDimension
from tas.engine.condition import DBL_LEVELS, evaluate_close
from scripts.scan_condition import evaluate_condition


class _FakeHub:
    def available(self, capability):
        return True

    def describe(self):
        return {}

    def get_bars(self, *args, **kwargs):
        raise AssertionError("测试不应取数")


def test_fast_matches_full_dimension(synthetic_bars):
    full = TechnicalDimension().analyze(
        DimensionContext(
            instrument=synthetic_bars.instrument,
            hub=_FakeHub(),
            as_of=synthetic_bars.last_date,
            config={},
            bars=synthetic_bars,
        )
    )
    expected = evaluate_condition(full.readings)
    fast = evaluate_close(
        synthetic_bars.frame["close"].to_numpy(dtype=float),
        low=synthetic_bars.frame["low"].to_numpy(dtype=float),
    )
    assert fast["any"] == expected["any"]
    assert fast["matched_groups"] == expected["matched_groups"]
    for group in ("第1组", "第2组", "第3组"):
        assert fast["groups"][group]["势方向"] == expected["groups"][group]["势方向"]
        assert fast["groups"][group]["段方向"] == expected["groups"][group]["段方向"]
        assert fast["groups"][group]["dbL_active"] == expected["groups"][group]["dbL_active"]


def test_all_dbl_levels_present_and_segment_bases():
    names = {name for name, _, _ in DBL_LEVELS}
    assert {"DBL_1N", "DBL_2N", "DBL_4N", "DBL_8N", "DBL_16N"} <= names


def test_restriction_uses_segment_level(synthetic_bars):
    result = evaluate_close(
        synthetic_bars.frame["close"].to_numpy(dtype=float),
        low=synthetic_bars.frame["low"].to_numpy(dtype=float),
    )
    assert result["groups"]["第1组"]["restriction_segment_base"] == 16
    assert result["groups"]["第2组"]["restriction_segment_base"] == 32
    assert result["groups"]["第3组"]["restriction_segment_base"] == 64
