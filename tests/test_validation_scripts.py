"""验证/监控脚本的纯逻辑测试（离线；不取数、不联网）。

覆盖：事件研究跨标的汇总、多周期帧检查、性能基准结构、背离告警 diff/状态/输出。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts import bench_divergence, cross_market_check, divergence_alert, validate_divergence


def _frame(n: int = 400, seed: int = 4) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, 1.0, n))
    idx = pd.bdate_range("2020-01-02", periods=n)
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 1.0}, index=idx)


class TestValidateAggregate:
    def test_aggregate_means(self):
        results = [
            {"horizons": [1, 5], "pooled": {"1": {"n": 4, "mean": 0.01}, "5": {"n": 2, "mean": 0.02}}},
            {"horizons": [1, 5], "pooled": {"1": {"n": 6, "mean": 0.03}, "5": {"n": 0, "mean": None}}},
        ]
        agg = validate_divergence.aggregate(results)
        assert agg["symbols"] == 2
        assert agg["by_horizon"]["1"]["symbols_with_events"] == 2
        assert agg["by_horizon"]["1"]["total_event_samples"] == 10
        assert agg["by_horizon"]["1"]["mean_of_symbol_means"] == 0.02
        assert agg["by_horizon"]["5"]["symbols_with_events"] == 1

    def test_parse_horizons(self):
        assert validate_divergence.parse_horizons("1,3,5") == (1, 3, 5)
        try:
            validate_divergence.parse_horizons("0,3")
        except Exception as exc:
            assert "正整数" in str(exc)
        else:
            raise AssertionError("应拒绝 0")


class TestCrossMarket:
    def test_check_frame_ok(self):
        result = cross_market_check.check_frame(_frame())
        assert result["checks"]["direction_domain"] is True
        assert result["checks"]["no_future_function"] is True
        assert result["ok"] is True

    def test_short_frame_marks_issue(self):
        result = cross_market_check.check_frame(_frame(3))
        assert result["ok"] is False
        assert any("样本过短" in item for item in result["issues"])


class TestBench:
    def test_benchmark_shape(self):
        summary = bench_divergence.benchmark([64, 128], repeats=1, symbols=100, workers=2)
        assert [row["bars"] for row in summary["rows"]] == [64, 128]
        assert all(row["seconds"] >= 0 for row in summary["rows"])
        assert summary["projection"]["symbols"] == 100


class TestAlert:
    def test_diff_events_and_state(self, tmp_path):
        previous = {"sh600519": ["DBL_1N@10"]}
        current = [
            {"symbol": "sh600519", "level": "DBL_1N", "bar": 10},
            {"symbol": "sh600519", "level": "DBL_1N", "bar": 20},
            {"symbol": "sh000001", "level": "TOP_2N", "bar": 30},
        ]
        new, seen = divergence_alert.diff_events(previous, current)
        assert [event["bar"] for event in new] == [20, 30]
        assert "DBL_1N@20" in seen["sh600519"]
        state_path = tmp_path / "state.json"
        divergence_alert.save_state({"schema": 1, "seen": seen}, state_path)
        assert divergence_alert.load_state(state_path)["seen"]["sh600519"] == ["DBL_1N@10", "DBL_1N@20"]

    def test_build_markdown(self):
        payload = {"generated_at": "2026-01-01T00:00:00", "symbols": ["sh600519"], "baseline": False, "new_events": []}
        text = divergence_alert.build_markdown(payload)
        assert "背离告警" in text and "不构成买卖建议" in text

    def test_collect_events_structure(self, monkeypatch):
        fake = {
            "levels": {
                "DBL_1N": {
                    "direction": "bottom",
                    "events": [{"bar": 5, "date": "2026-01-06", "child_sum_dev": -1.2, "reference_extreme": -3.4, "bars_since_parent_extreme": 4}],
                }
            }
        }
        monkeypatch.setattr(divergence_alert.divergence, "analyze", lambda df, N=1.0: fake)
        df = _frame(20)
        events = divergence_alert.collect_events("sh600519", df)
        assert len(events) == 1
        assert events[0]["symbol"] == "sh600519" and events[0]["level"] == "DBL_1N"
        assert events[0]["date"] == "2026-01-06"

    def test_first_run_is_baseline(self, tmp_path, monkeypatch):
        # 首次运行：建立基线但不产生告警
        fake = {"levels": {"DBL_1N": {"direction": "bottom", "events": [{"bar": 1, "date": "d", "child_sum_dev": -1, "reference_extreme": -2, "bars_since_parent_extreme": 1}]}}}

        class FakeBar:
            frame = _frame(20)
            source = "synthetic"

        class FakeFeed:
            def __init__(self, **kwargs):
                pass

            def fetch(self, symbol, start="2018-01-01"):
                return FakeBar()

        monkeypatch.setattr(divergence_alert, "DataFeed", FakeFeed)
        monkeypatch.setattr(divergence_alert.divergence, "analyze", lambda df, N=1.0: fake)
        state = tmp_path / "state.json"
        payload = divergence_alert.run(["sh600519"], synthetic=True, state_path=state, output_dir=tmp_path / "out")
        assert payload["baseline"] is True
        assert payload["new_events"] == []
        assert state.exists()
        # 第二次相同事件：不是新事件，也不再是 baseline
        payload2 = divergence_alert.run(["sh600519"], synthetic=True, state_path=state, output_dir=tmp_path / "out")
        assert payload2["baseline"] is False
        assert payload2["new_events"] == []
