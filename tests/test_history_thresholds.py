"""选股按组历史门槛：第1组258、第2组514、第3组1026（4×高档+2）。"""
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
    MIN_BARS_FOR_ALL_GROUPS,
    MIN_BARS_FOR_ANY_GROUP,
    MIN_BARS_FOR_GROUP_1,
    MIN_BARS_FOR_GROUP_2,
    MIN_BARS_FOR_GROUP_3,
    evaluate_close,
    minimum_bars_for_base,
)


def test_selection_thresholds_are_per_group_and_all_entrypoints_agree():
    assert minimum_bars_for_base(64) == 258
    assert minimum_bars_for_base(128) == 514
    assert minimum_bars_for_base(256) == 1026
    assert (MIN_BARS_FOR_GROUP_1, MIN_BARS_FOR_GROUP_2, MIN_BARS_FOR_GROUP_3) == (258, 514, 1026)
    assert MIN_BARS_FOR_ANY_GROUP == 258
    assert MIN_BARS_FOR_ALL_GROUPS == 1026
    for module in (realtime_scan, tdx_local_scan, cloud_select, prefetch_long_history):
        assert module.MIN_BARS_FOR_ANY_GROUP == 258
    assert prefetch_bars.MIN_BARS == 1026
    assert scan_condition.MIN_BARS_FOR_THIRD_GROUP == 1026


def test_evaluate_close_enables_only_groups_with_enough_history():
    cases = [
        (257, (False, False, False)),
        (258, (True, False, False)),
        (513, (True, False, False)),
        (514, (True, True, False)),
        (1025, (True, True, False)),
        (1026, (True, True, True)),
    ]
    for n, expected_old in cases:
        close = np.linspace(100.0, 120.0, n)
        result = evaluate_close(close, low=close)
        assert result["history_bars"] == n
        assert result["any_group_available"] == (n >= 258)
        assert result["all_groups_available"] == (n >= 1026)
        old = tuple(result["groups"][g]["history_ok"] for g in ("第1组", "第2组", "第3组"))
        new = tuple(result["new_groups"][g]["history_ok"] for g in ("新第1组", "新第2组", "新第3组"))
        assert old == expected_old
        assert new == expected_old
        assert all(d["hit"] is False for g, d in result["groups"].items() if not d["history_ok"])
        assert all(d["hit"] is False for g, d in result["new_groups"].items() if not d["history_ok"])


def test_cached_long_history_uses_any_group_threshold(tmp_path: Path, monkeypatch):
    rows = [{"datetime": "20240102", "close": 10.0, "low": 9.0}] * 257
    payload = {"symbol": "sh600000", "as_of": "20261230", "rows": rows}
    (tmp_path / "sh600000.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(realtime_scan, "LONG_HISTORY_DIR", tmp_path)
    assert realtime_scan.load_cached_long_history("sh600000", "20261230") == []

    rows.append({"datetime": "20240103", "close": 10.0, "low": 9.0})
    (tmp_path / "sh600000.json").write_text(json.dumps(payload), encoding="utf-8")
    assert len(realtime_scan.load_cached_long_history("sh600000", "20261230")) == 258


def test_top_level_history_summary_scales_with_N():
    close = np.linspace(100.0, 120.0, 300)
    result = evaluate_close(close, N=2.0, low=close)
    assert result["any_group_min_bars"] == 514
    assert result["all_groups_min_bars"] == 2050
    assert result["any_group_available"] is False
    assert result["all_groups_available"] is False
    assert [result["groups"][g]["min_bars"] for g in ("第1组", "第2组", "第3组")] == [514, 1026, 2050]

    enough = evaluate_close(np.linspace(100.0, 120.0, 600), N=2.0, low=np.linspace(100.0, 120.0, 600))
    assert enough["any_group_min_bars"] == 514
    assert enough["any_group_available"] is True
    assert enough["all_groups_available"] is False
    assert enough["groups"]["第1组"]["history_ok"] is True
    assert enough["groups"]["第2组"]["history_ok"] is False


def test_realtime_scan_uses_258_as_minimum_any_group(monkeypatch):
    quote = {
        "price": 10.0, "low": 9.0, "name": "测试", "pct": 0.0,
        "quote_date": "20200101", "quote_time": "2020-01-01T15:00:00+08:00",
    }
    monkeypatch.setattr(realtime_scan, "fetch_quotes", lambda symbols: {"sh600000": quote})
    monkeypatch.setattr(realtime_scan, "load_paths", lambda root: {"sh600000": Path("dummy.day")})
    monkeypatch.setattr(realtime_scan, "build_events", lambda path: {})
    monkeypatch.setattr(realtime_scan.tdxdata, "adjust_bars", lambda bars, *args, **kwargs: bars)

    bars = [{"datetime": "20200101", "close": 10.0, "low": 9.0, "open": 10.0, "high": 10.0} for _ in range(257)]
    monkeypatch.setattr(realtime_scan, "parse_day", lambda path: bars)
    result = realtime_scan.scan_once(Path("unused"), ["sh600000"])
    assert result["errors"]["sh600000"] == "日线不足 258 根"
    assert result["analyzed"] == 0

    bars.append({"datetime": "20200101", "close": 10.0, "low": 9.0, "open": 10.0, "high": 10.0})
    result = realtime_scan.scan_once(Path("unused"), ["sh600000"])
    assert result["errors"] == {}
    assert result["analyzed"] == 1


def test_realtime_scan_uses_cached_long_history_when_local_bars_are_below_258(monkeypatch):
    quote = {
        "price": 10.0, "low": 9.0, "name": "测试", "pct": 0.0,
        "quote_date": "20200101", "quote_time": "2020-01-01T15:00:00+08:00",
    }
    monkeypatch.setattr(realtime_scan, "fetch_quotes", lambda symbols: {"sh600000": quote})
    monkeypatch.setattr(realtime_scan, "load_paths", lambda root: {"sh600000": Path("dummy.day")})
    monkeypatch.setattr(realtime_scan, "build_events", lambda path: {})
    monkeypatch.setattr(realtime_scan.tdxdata, "adjust_bars", lambda bars, *args, **kwargs: bars)
    local_bars = [{"datetime": "20200101", "close": 10.0, "low": 9.0, "open": 10.0, "high": 10.0} for _ in range(100)]
    cached = [{"datetime": "20200101", "close": 10.0, "low": 9.0} for _ in range(258)]
    monkeypatch.setattr(realtime_scan, "parse_day", lambda path: local_bars)
    monkeypatch.setattr(realtime_scan, "load_cached_long_history", lambda symbol, as_of: cached)

    result = realtime_scan.scan_once(Path("unused"), ["sh600000"])
    assert result["errors"] == {}
    assert result["analyzed"] == 1
