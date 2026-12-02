"""均线多头（JX）测试：比较/区间状态机/公式对拍/镜像对称/截断不变/维度接入。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tas.engine import ma_alignment as ma
from tas.engine.fenxingbiduanshi import lines_by_base


def _df(close: np.ndarray) -> pd.DataFrame:
    return pd.DataFrame({"close": close}, index=pd.bdate_range("2020-01-02", periods=len(close)))


def _trend(n: int = 1200) -> np.ndarray:
    return 100 * np.exp(np.linspace(0, 0.8, n) + np.sin(np.arange(n) / 40) * 0.03)


class TestCompare:
    def test_gt_lt_tolerance(self):
        a = np.array([1.0, 1.0, 1.0 + 1e-9, np.nan])
        b = np.array([1.0, 1.0 + 1e-6, 1.0, 1.0])
        assert not ma.gt(a, b, 1e-12)[0]
        assert not ma.gt(a, b, 1e-12)[1]
        assert ma.lt(a, b, 1e-12)[1]
        assert not ma.gt(a, b, 1e-12)[3]
        assert ma.ge(a, b, 1e-12)[2] or ma.gt(a, b, 1e-12)[2]

    def test_episode_start(self):
        above = np.array([True, True, False, True, True])
        start, active = ma.episode_start(above)
        assert list(start) == [0, 0, 0, 3, 3]
        assert list(active) == [True, True, False, True, True]


class TestSeries:
    def test_formula_matches_independent_reference(self):
        close = _trend(1000)
        got = ma.series(close, config=ma.AlignmentConfig(directions=("bull",), bases=(32,)))
        f, m, s = lines_by_base(close, 32, N=1.0)
        above1 = f > s
        above2 = m > s
        strict_below2 = m < s
        expected = np.zeros(close.size, dtype=bool)
        first_valid = int(np.flatnonzero(np.isfinite(f) & np.isfinite(m) & np.isfinite(s))[0])
        for i in range(close.size):
            if not (above1[i] and above2[i]):
                continue
            below1 = np.flatnonzero(strict_below2[: i + 1])
            below_fast = np.flatnonzero((f < s)[: i + 1])
            # EVERY 从最后一次严格反向之后整窗为真；相等/NaN 都会打断。
            anchor_fast = below_fast[-1] if below_fast.size else first_valid - 1
            anchor_mid = below1[-1] if below1.size else first_valid - 1
            if not (np.all(above1[anchor_fast + 1:i + 1]) and np.all(above2[anchor_mid + 1:i + 1])):
                continue
            # 条件 3：从未 below 时按 BARSLAST=0、REF(MA4,0)=MA4，第三项成立。
            if below1.size == 0:
                expected[i] = True
                continue
            ref = s[below1[-1]]
            if s[i] >= ref - 1e-9 * max(abs(s[i]), abs(ref), 1.0):
                expected[i] = True
        np.testing.assert_array_equal(got["JX_32N"]["active"], expected)

    def test_mirror_bear_equals_bull_of_negated(self):
        close = _trend(900)
        bull = ma.series(close, config=ma.AlignmentConfig(directions=("bull",)))
        bear = ma.series(-close, config=ma.AlignmentConfig(directions=("bear",)))
        for base in ma.DEFAULT_BASES:
            np.testing.assert_array_equal(
                bull[f"JX_{base}N"]["active"],
                bear[f"JXK_{base}N"]["active"],
                err_msg=str(base),
            )

    def test_truncation_invariance(self):
        close = _trend(900)
        full = ma.series(close)
        for cut in (500, 800):
            part = ma.series(close[:cut])
            for name in full:
                np.testing.assert_array_equal(full[name]["active"][:cut], part[name]["active"], err_msg=f"{name}@{cut}")


class TestAnalyze:
    def test_strong_trend_has_bull_condition(self):
        result = ma.analyze(_df(_trend(1500)))
        assert "JX_32N" in result["active"]
        assert result["active_count"] >= 1
        for name, item in result["levels"].items():
            assert item["direction"] == "bull"
            assert item["status"] in ("ok", "no_signal", "no_cross", "insufficient")
            if item["active"]:
                assert item["continuous_fast"] and item["continuous_mid"] and item["slow_ok"]
                assert item["slow_ref"] is not None
                assert item["events"]

    def test_short_data_marks_insufficient(self):
        result = ma.analyze(_df(np.linspace(10, 11, 40)))
        assert result["levels"]["JX_256N"]["status"] == "insufficient"
        assert result["any"] is False

    def test_config_validation(self):
        with pytest.raises(ValueError):
            ma.AlignmentConfig(bases=(0,))
        with pytest.raises(ValueError):
            ma.AlignmentConfig(directions=("sideways",))
        with pytest.raises(ValueError):
            ma.AlignmentConfig(rel_eps=-1.0)
