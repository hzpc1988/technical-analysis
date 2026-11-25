"""背离事件研究测试（离线、确定性）：前向收益、非重叠采样、基准、样本外、多重检验。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import importlib

es = importlib.import_module("tas.validation.event_study")


class TestForwardReturn:
    def test_known_values(self):
        out = es.forward_return(np.array([100.0, 110.0, 99.0]), 1)
        assert np.isclose(out[0], 0.1)
        assert np.isclose(out[1], -0.1)
        assert np.isnan(out[2])

    def test_invalid_horizon(self):
        with pytest.raises(ValueError):
            es.forward_return(np.array([1.0, 2.0]), 0)


class TestEventStudy:
    @staticmethod
    def _df(n=40):
        close = np.linspace(100, 120, n)
        return pd.DataFrame({"close": close}, index=pd.bdate_range("2026-01-01", periods=n))

    def test_counts_and_forward_values(self, monkeypatch):
        df = self._df(40)
        active = np.zeros(40, dtype=bool)
        active[[2, 12]] = True

        def fake_series(close, N=1.0, config=None):
            return {"DBL_1N": {"active": active, "direction": "bottom"}}

        monkeypatch.setattr(es.divergence, "series", fake_series)
        result = es.event_study(df, horizons=(1,), N=1.0)
        entry = result["levels"]["DBL_1N"]["returns"]["1"]
        close = df["close"].to_numpy()
        expected = close[[3, 13]] / close[[2, 12]] - 1
        assert entry["n"] == 2
        assert np.isclose(entry["mean"], expected.mean())
        assert result["events"]["DBL_1N"]["bars"] == [2, 12]
        assert result["multiple_testing"]["tests"] >= 1
        alpha = result["multiple_testing"]["bonferroni_alpha"]
        assert alpha is None or 0.0 <= alpha <= 0.05

    def test_non_overlapping_selection(self):
        assert es._non_overlapping([1, 2, 5, 10], 3) == [1, 5, 10]

    def test_oos_split_and_schema(self, monkeypatch):
        df = self._df(60)
        active = np.zeros(60, dtype=bool)
        active[[2, 10, 30, 50]] = True

        def fake_series(close, N=1.0, config=None):
            return {"TOP_2N": {"active": active, "direction": "top"}}

        monkeypatch.setattr(es.divergence, "series", fake_series)
        result = es.event_study(df, horizons=(1, 5))
        assert result["out_of_sample"]["split_bar"] > 0
        assert "1" in result["out_of_sample"]["in_sample"]
        assert "5" in result["out_of_sample"]["out_of_sample"]
        text = es.summarize_event_study(result)
        assert "背离事件研究" in text and "样本外" in text
        assert result["disclaimer"]

    def test_empty_df_raises(self):
        with pytest.raises(ValueError):
            es.event_study(pd.DataFrame({"close": []}))
