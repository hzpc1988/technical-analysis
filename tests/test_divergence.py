"""背离 v2 测试：更精准（补偿求和/掩码）、更通用（双向/可配置）、更实用（事件/质量标记）。

对拍不依赖通达信软件：用独立循环写法的参考实现对拍公式；用镜像不变性/截断不变性
证明顶背离与底背离的对称性与无未来函数；用核心 dev_series 对拍补偿求和。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tas.engine import divergence as dv
from tas.engine.fenxingbiduanshi import dev_series, direction, lines_by_base


# ---------------------------------------------------------------------------
# 通达信函数 / 动态窗口
# ---------------------------------------------------------------------------
class TestHelpers:
    def test_ref_and_barslast(self):
        assert np.isnan(dv.tdx_ref(np.array([1.0, 2.0]), 1)[0])
        out = dv.tdx_barslast([False, True, False, True])
        assert np.isnan(out[0]) and out[1] == 0 and out[2] == 1 and out[3] == 0
        assert np.isnan(dv.tdx_barslast([False, False])).all()

    def test_rolling_naive_vs_deque(self):
        rng = np.random.default_rng(11)
        x = rng.normal(size=600)
        cond = rng.random(600) < 0.08
        n = dv.tdx_barslast(cond) + 1.0
        for mode, fn in (("max", np.nanmax), ("min", np.nanmin)):
            fast = dv._rolling_extreme(x, n, mode)
            slow = dv._rolling_naive(x, n, fn)
            np.testing.assert_allclose(fast, slow, equal_nan=True)

    def test_rolling_zero_or_nan_window(self):
        x = np.array([1.0, 2.0, 3.0])
        out = dv._rolling_naive(x, np.array([1.0, np.nan, 0.0]), np.nanmax)
        assert out[0] == 1.0 and np.isnan(out[1]) and np.isnan(out[2])


# ---------------------------------------------------------------------------
# 补偿求和 vs 核心实现
# ---------------------------------------------------------------------------
class TestPrecision:
    def test_compensated_close_to_core(self):
        rng = np.random.default_rng(5)
        close = 100 + np.cumsum(rng.normal(0, 1.0, 1200))
        f, m, s = lines_by_base(close, 16, N=1.0)
        d = direction(f, m, s)
        core = dev_series(f, m, s, d)["SUM_DEV"]
        precise = dv.dev_series_precise(f, m, s, d)["SUM_DEV"]
        mask = np.isfinite(core) & np.isfinite(precise)
        assert mask.any()
        scale = np.maximum(np.abs(core[mask]), 1.0)
        assert np.max(np.abs(precise[mask] - core[mask]) / scale) < 1e-10

    def test_no_sentinel_collision(self):
        """极大价格/离差场景不应因 999999 哨兵把真实值当无效。"""
        rng = np.random.default_rng(9)
        close = 2_000_000 + np.cumsum(rng.normal(0, 5000, 900))
        result = dv.analyze(pd.DataFrame({"close": close}))
        assert isinstance(result["active"], list)  # 不崩溃、状态正常

    def test_config_fingerprint_stable(self):
        config = dv.DivergenceConfig()
        assert config.fingerprint() == dv.DivergenceConfig().fingerprint()
        other = dv.DivergenceConfig(directions=("bottom",))
        assert other.fingerprint() != config.fingerprint()


# ---------------------------------------------------------------------------
# 公式对拍：独立参考实现（底背离）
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


def _reference_bottom(close, child_base, parent_base):
    def group(base):
        b = int(base.replace("N", ""))
        f, m, s = lines_by_base(close, b, N=1.0)
        d = direction(f, m, s)
        return {"f": f, "direction": d, "sum_dev": dev_series(f, m, s, d)["SUM_DEV"]}

    child, parent = group(child_base), group(parent_base)
    cd, pd, cf = child["direction"], parent["direction"], child["f"]
    up_flip = (pd == 1) & (np.r_[np.nan, pd[:-1]] == -1)
    n1 = _ref_barslast(up_flip) + 1.0
    hh = _ref_rolling(cf, n1, np.nanmax)
    peak = (cf == hh) & (pd == 1)
    n2 = _ref_barslast(peak)
    x = np.where(cd == -1, child["sum_dev"], np.nan)
    prior = _ref_rolling(x, n2, np.nanmin)
    return (pd == -1) & (cd == -1) & np.isfinite(prior) & (child["sum_dev"] > prior)


class TestNumericalBoundary:
    def test_exact_tie_is_not_divergence(self):
        """严格 >：SUM_DEV 与窗口最小值相等时不算背离（不做浮点噪声容差）。"""
        n = 6
        child = {
            "direction": np.array([-1] * n, dtype=int),
            "f": np.zeros(n),
            "sum_dev_precise": np.array([np.nan, np.nan, np.nan, -2.0, -2.0, -2.0]),
            "dev_precise": np.array([np.nan, np.nan, np.nan, -1.0, -1.0, -1.0]),
            "sum_dev_core": np.full(n, np.nan),
            "dev_core": np.full(n, np.nan),
        }
        parent = {"direction": np.array([-1, 1, 1, -1, -1, -1], dtype=int), "f": np.arange(6, dtype=float)}
        out = dv._bottom_pair(child, parent, dv.DivergenceConfig(directions=("bottom",), numerical="compensated"))
        assert out["prior_low"][3] == out["child_sum_dev"][3] == -2.0
        assert not out["active"][3] and not out["active"][4]


class TestFormula:
    def test_bottom_matches_independent_reference(self):
        rng = np.random.default_rng(20261113)
        close = 100 + np.cumsum(rng.normal(0, 1.0, 700))
        close = np.maximum(close, 1.0)
        config = dv.DivergenceConfig(directions=("bottom",), numerical="naive")
        got = dv.series(close, config=config)
        for name, child_base, parent_base in config.levels:
            expected = _reference_bottom(close, child_base, parent_base)
            np.testing.assert_array_equal(got[name]["active"], expected, err_msg=name)

    def test_mirror_symmetry_top_equals_bottom_of_negated(self):
        """价格镜像下：close 的顶背离 == (-close) 的底背离（同一档）。"""
        rng = np.random.default_rng(21)
        close = 100 + np.cumsum(rng.normal(0, 1.0, 800))
        full = dv.series(close)
        mirror = dv.series(-close, config=dv.DivergenceConfig(directions=("bottom",)))
        for level in ("1N", "2N", "4N", "8N", "16N"):
            np.testing.assert_array_equal(
                full[f"TOP_{level}"]["active"],
                mirror[f"DBL_{level}"]["active"],
                err_msg=level,
            )

    def test_truncation_invariance_no_future(self):
        """第 i 根只依赖 ≤i 根：截断重算的 active 前缀必须与全量一致。"""
        rng = np.random.default_rng(33)
        close = 100 + np.cumsum(rng.normal(0, 1.0, 900))
        full = dv.series(close)
        for cut in (400, 700):
            part = dv.series(close[:cut])
            for name in full:
                np.testing.assert_array_equal(full[name]["active"][:cut], part[name]["active"], err_msg=f"{name}@{cut}")


# ---------------------------------------------------------------------------
# analyze / 事件 / 质量标记 / 配置
# ---------------------------------------------------------------------------
class TestAnalyze:
    def test_shape_status_events(self):
        rng = np.random.default_rng(7)
        close = 50 + np.cumsum(rng.normal(0, 0.8, 900))
        result = dv.analyze(pd.DataFrame({"close": close}))
        assert result["direction"] == "both"
        assert len(result["levels"]) == 10
        assert result["config"]["fingerprint"]
        assert result["assumptions"]
        for name, item in result["levels"].items():
            assert item["direction"] in ("bottom", "top")
            assert item["status"] in ("ok", "no_divergence", "insufficient", "no_parent_extreme")
            if item["active"]:
                assert item["events"] and item["events"][-1]["bar"] <= len(close) - 1

    def test_custom_levels_and_dev_compare(self):
        rng = np.random.default_rng(8)
        close = 80 + np.cumsum(rng.normal(0, 1.0, 600))
        config = dv.DivergenceConfig(
            directions=("bottom",),
            compare="dev",
            levels=(("MY_2N", "2N", "8N"),),
            top_levels=(),
        )
        result = dv.analyze(pd.DataFrame({"close": close}), config=config)
        assert list(result["levels"]) == ["MY_2N"]
        assert result["levels"]["MY_2N"]["child_group"] == "2N"
        assert result["config"]["compare"] == "dev"

    def test_short_series_marks_insufficient(self):
        result = dv.analyze(pd.DataFrame({"close": [10.0, 10.1, 9.9]}))
        assert result["degraded"]
        assert all(item["status"] in ("insufficient", "no_divergence", "no_parent_extreme") for item in result["levels"].values())

    def test_bad_config_rejected(self):
        with pytest.raises(ValueError):
            dv.DivergenceConfig(directions=("sideways",))
        with pytest.raises(ValueError):
            dv.DivergenceConfig(compare="price")
        with pytest.raises(ValueError):
            dv.DivergenceConfig(numerical="float32")


class TestSumDevSemantics:
    def test_current_above_min_of_down_segment(self):
        """底背离第5点：当前 SUM_DEV > 向下段最小 SUM_DEV，负数越大（越接近0）越通过。"""
        child = {
            "direction": np.array([-1, -1, -1, -1, -1], dtype=float),
            "f": np.array([1.0, 2.0, 3.0, 2.0, 1.0]),
            "sum_dev_precise": np.array([-100.0, -100.0, -100.0, -100.0, -80.0]),
            "dev_precise": np.array([-1.0, -1.0, -1.0, -1.0, -1.0]),
            "sum_dev_core": np.full(5, np.nan),
            "dev_core": np.full(5, np.nan),
        }
        parent = {"direction": np.array([-1, 1, 1, -1, -1], dtype=float), "f": np.array([1.0, 2.0, 3.0, 2.0, 1.0])}
        out = dv._bottom_pair(child, parent, dv.DivergenceConfig(directions=("bottom",), numerical="compensated"))
        assert out["prior_low"][4] == -100.0
        assert not out["active"][3]
        assert out["active"][4]
