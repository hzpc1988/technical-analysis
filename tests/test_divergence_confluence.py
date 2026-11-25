"""背离组合描述（confluence）测试：只描述事实，不设阈值、不给建议。"""
from __future__ import annotations

from tas.engine import divergence_confluence as dconf


def _levels(**active):
    return {"levels": {name: {"direction": "bottom" if name.startswith("DBL") else "top", "active": bool(hit)} for name, hit in active.items()}}


class TestConfluence:
    def test_mixed_bottom_and_top(self):
        data = _levels(DBL_1N=True, DBL_2N=False, TOP_4N=True, TOP_16N=False)
        out = dconf.summarize(data)
        assert out["active_count"] == 2
        assert out["bottom_count"] == 1 and out["top_count"] == 1
        assert out["direction_state"] == "mixed"
        assert out["bottom_levels"] == ["DBL_1N"]
        assert out["top_levels"] == ["TOP_4N"]
        assert out["confluence"] == "multi"
        assert out["body_levels"] == ["DBL_1N", "TOP_4N"]
        assert out["major_levels"] == []  # 4N 属于 body；major 是 >=8N
        assert "不构成买卖建议" in out["note"]

    def test_none(self):
        out = dconf.summarize(_levels(DBL_1N=False))
        assert out["active_count"] == 0
        assert out["direction_state"] == "none"
        assert out["confluence"] == "none"

    def test_single_bottom(self):
        out = dconf.summarize(_levels(DBL_16N=True))
        assert out["direction_state"] == "bottom_only"
        assert out["confluence"] == "single"
        assert out["max_bottom_base"] == 16

    def test_context_from_strength(self):
        strength = {
            "resonance": "四项同向",
            "resonance_dir": -1,
            "levels": {"段": {"direction": -1, "state": "弱"}, "势": {"direction": -1, "state": "极弱"}},
        }
        out = dconf.summarize(_levels(DBL_1N=True), strength)
        assert out["context"]["resonance_dir"] == -1
        assert out["context"]["seg_state"] == "弱"
        assert out["context"]["shi_state"] == "极弱"

    def test_missing_input_is_not_guessed(self):
        out = dconf.summarize(None)
        assert out["active_count"] == 0 and out["context"] == {}
