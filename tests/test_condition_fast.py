"""快速条件求值与完整维度同口径测试（离线）。"""
from __future__ import annotations

from tas.dimensions.base import DimensionContext
from tas.dimensions.technical import TechnicalDimension
from tas.engine.condition import evaluate_close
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
    fast = evaluate_close(synthetic_bars.frame["close"].to_numpy(dtype=float))
    assert fast["any"] == expected["any"]
    assert fast["matched_groups"] == expected["matched_groups"]
    for group in ("第1组", "第2组", "第3组"):
        assert fast["groups"][group]["势方向"] == expected["groups"][group]["势方向"]
        assert fast["groups"][group]["段方向"] == expected["groups"][group]["段方向"]
        assert fast["groups"][group]["dbL_active"] == expected["groups"][group]["dbL_active"]
