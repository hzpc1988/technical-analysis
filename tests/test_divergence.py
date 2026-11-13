"""背离（底背离）复刻测试：通达信函数、公式逐行、五档映射、维度接入。

全部离线；公式参考实现用独立的循环写法对拍，避免与主实现共用同一段错误逻辑。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tas.engine import divergence as dv


# ---------------------------------------------------------------------------
# 通达信标准函数
# ---------------------------------------------------------------------------
class TestTdxHelpers:
    def test_ref(self):
        out = dv.tdx_ref(np.array([1.0, 2.0, 3.0]), 1)
        assert np.isnan(out[0]) and out[1] == 1.0 and out[2] == 2.0

    def test_barslast(self):
        out = dv.tdx_barslast([False, True, False, True, False])
        assert np.isnan(out[0])
        assert out[1] == 0 and out[2] == 1 and out[3] == 0 and out[4] == 1

    def test_barslast_never_true(self):
        out = dv.tdx_barslast([False, False])
        assert np.isnan(out).all()

    def test_hhv_llv(self):
        x = np.array([1.0, 3.0, 2.0, 5.0])
        assert np.allclose(dv.tdx_hhv(x, 2), [1.0, 3.0, 3.0, 5.0])
        assert np.allclose(dv.tdx_llv(x, 2), [1.0, 1.0, 2.0, 2.0])

    def test_hhv_dynamic_window(self):
        x = np.array([1.0, 3.0, 2.0, 4.0])
        out = dv.tdx_hhv(x, np.array([1.0, 2.0, np.nan, 0.0]))
        assert out[0] == 1.0 and out[1] == 3.0
        assert np.isnan(out[2]) and np.isnan(out[3])

    def test_if(self):
        out = dv.tdx_if(np.array([True, False]), np.array([1.0, 2.0]), 999999.0)
        assert out[0] == 1.0 and out[1] == 999999.0


# ---------------------------------------------------------------------------
# 公式逐行：独立参考实现
# ---------------------------------------------------------------------------
def _ref_barslast(cond):
    out = np.full(len(cond), np.nan)
    last = -1
    for i, hit in enumerate(cond):
        if hit:
            last = i
        if last >= 0:
            out[i] = i - last
    return out


def _ref_rolling(x, n, fn):
    out = np.full(len(x), np.nan)
    for i in range(len(x)):
        w = n[i]
        if not np.isfinite(w) or w <= 0:
            continue
        start = max(0, i - int(w) + 1)
        vals = x[start:i + 1]
        vals = vals[np.isfinite(vals)]
        if vals.size:
            out[i] = fn(vals)
    return out


def _reference_pair(child, parent):
    """独立复刻甲方公式（不使用 divergence 的内部函数）。"""
    cd = child["direction"]
    pd = parent["direction"]
    cf = child["f"]
    up_flip = (pd == 1) & (np.r_[np.nan, pd[:-1]] == -1)
    n1 = _ref_barslast(up_flip) + 1.0
    ma1_high = _ref_rolling(cf, n1, np.nanmax)
    peak = (cf == ma1_high) & (pd == 1)
    n2 = _ref_barslast(peak)
    sentinel = np.where(cd == -1, child["sum_dev"], 999999.0)
    prior_low = _ref_rolling(sentinel, n2, np.nanmin)
    out = (pd == -1) & (cd == -1) & (child["sum_dev"] > prior_low)
    return np.where(np.isfinite(prior_low) & np.isfinite(child["sum_dev"]), out, False)


class TestFormulaParity:
    def test_series_matches_independent_reference(self):
        rng = np.random.default_rng(20261113)
        close = 100 + np.cumsum(rng.normal(0, 1.0, 600))
        close = np.maximum(close, 1.0)
        groups = dv._prepare(close, 1.0)
        for name, (cb, pb) in dv.DIVERGENCE_PAIRS:
            got = dv._pair_series(groups[cb], groups[pb])["dbl"]
            expected = _reference_pair(groups[cb], groups[pb])
            np.testing.assert_array_equal(got, expected, err_msg=name)

    def test_handcrafted_bottom_divergence(self):
        """父层由下转上、快线见顶后转下；子层向下段的离差和比前一段更大（更弱）→ 底背离。"""
        n = 12
        parent = {
            "direction": np.array([-1, -1, 1, 1, 1, -1, -1, -1, -1, -1, -1, -1], dtype=float),
            "f": np.array([10, 11, 12, 15, 16, 14, 12, 10, 9, 8, 7, 6], dtype=float),
        }
        child = {
            "direction": np.array([-1, -1, -1, -1, 1, -1, -1, -1, -1, -1, -1, -1], dtype=float),
            "f": np.array([10, 11, 12, 13, 14, 12, 11, 10, 9, 8, 7, 6], dtype=float),
            # bar 5 是父层峰值后第一次子层向下段，离差和 -20；bar 7/8 后新的向下段离差和 -5（更弱）
            "sum_dev": np.array([0, 0, 0, 0, 0, -20, -20, -5, -5, -5, -5, -5], dtype=float),
            "dev": np.full(n, -1.0),
        }
        out = dv._pair_series(child, parent)
        assert out["dbl"][7] or out["dbl"][8]  # 峰值后出现更弱的向下段
        assert not out["dbl"][5]  # 峰值当根附近没有“前一段”可比

    def test_analyze_shape_and_assumptions(self):
        rng = np.random.default_rng(7)
        close = 50 + np.cumsum(rng.normal(0, 0.8, 320))
        close = np.maximum(close, 1.0)
        df = pd.DataFrame({"close": close})
        result = dv.analyze(df)
        assert result["direction"] == "bottom"
        assert set(result["levels"]) == set(dv.DIVERGENCE_LEVELS)
        assert isinstance(result["active"], list) and isinstance(result["any"], bool)
        assert len(result["assumptions"]) >= 4
        for name, item in result["levels"].items():
            assert item["child_group"] + "→" + item["parent_group"]
            assert isinstance(item["active"], bool)

    def test_short_series_does_not_crash(self):
        df = pd.DataFrame({"close": [10.0, 10.1, 9.9]})
        result = dv.analyze(df)
        assert result["any"] is False
