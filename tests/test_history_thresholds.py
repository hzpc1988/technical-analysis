"""选股完整历史门槛的统一测试：1,026 根（4×256 + 2）。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

import scripts.cloud_select as cloud_select
import scripts.prefetch_bars as prefetch_bars
import scripts.prefetch_long_history as prefetch_long_history
import scripts.realtime_scan as realtime_scan
import scripts.scan_condition as scan_condition
import scripts.tdx_local_scan as tdx_local_scan
from tas.engine.condition import (
    MIN_BARS_FOR_SELECTION,
    evaluate_close,
    minimum_bars_for_selection,
)


def test_selection_threshold_is_1026_and_all_entrypoints_share_it():
    assert minimum_bars_for_selection(1.0) == 1026
    assert MIN_BARS_FOR_SELECTION == 1026
    for module in (
        realtime_scan,
        tdx_local_scan,
        cloud_select,
        prefetch_bars,
        prefetch_long_history,
        scan_condition,
    ):
        assert module.MIN_BARS_FOR_SELECTION == MIN_BARS_FOR_SELECTION
    assert prefetch_bars.MIN_BARS == MIN_BARS_FOR_SELECTION
    assert scan_condition.MIN_BARS_FOR_THIRD_GROUP == MIN_BARS_FOR_SELECTION


def test_evaluate_close_refuses_short_history():
    close = np.linspace(100.0, 120.0, 1025)
    result = evaluate_close(close, low=close)
    assert result["insufficient_history"] is True
    assert result["history_required"] == MIN_BARS_FOR_SELECTION
    assert result["history_bars"] == 1025
    assert result["any"] is False
    assert all(not detail["hit"] for detail in result["groups"].values())
    assert all(not detail["hit"] for detail in result["new_groups"].values())

    enough = evaluate_close(np.linspace(100.0, 120.0, 1026), low=np.linspace(100.0, 120.0, 1026))
    assert enough["insufficient_history"] is False
    assert enough["history_required"] == 1026
    assert enough["history_bars"] == 1026


def test_cached_long_history_requires_full_selection_history(tmp_path: Path, monkeypatch):
    rows = [{"datetime": "20240102", "close": 10.0, "low": 9.0}] * 1025
    payload = {"symbol": "sh600000", "as_of": "20261230", "rows": rows}
    (tmp_path / "sh600000.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(realtime_scan, "LONG_HISTORY_DIR", tmp_path)
    assert realtime_scan.load_cached_long_history("sh600000", "20261230") == []

    rows.append({"datetime": "20240103", "close": 10.0, "low": 9.0})
    (tmp_path / "sh600000.json").write_text(json.dumps(payload), encoding="utf-8")
    assert len(realtime_scan.load_cached_long_history("sh600000", "20261230")) == 1026


def test_realtime_scan_skips_stock_with_1025_bars_and_says_1026(monkeypatch):
    bars = [{"datetime": "20200101", "close": 10.0, "low": 9.0, "open": 10.0, "high": 10.0} for _ in range(1025)]
    quote = {
        "price": 10.0, "low": 9.0, "name": "测试", "pct": 0.0,
        "quote_date": "20200101", "quote_time": "2020-01-01T15:00:00+08:00",
    }
    monkeypatch.setattr(realtime_scan, "fetch_quotes", lambda symbols: {"sh600000": quote})
    monkeypatch.setattr(realtime_scan, "load_paths", lambda root: {"sh600000": Path("dummy.day")})
    monkeypatch.setattr(realtime_scan, "build_events", lambda path: {})
    monkeypatch.setattr(realtime_scan, "parse_day", lambda path: bars)
    monkeypatch.setattr(realtime_scan.tdxdata, "adjust_bars", lambda bars, *args, **kwargs: bars)

    result = realtime_scan.scan_once(Path("unused"), ["sh600000"])
    assert result["errors"]["sh600000"] == "日线不足 1026 根"
    assert result["analyzed"] == 0
