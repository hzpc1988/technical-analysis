"""势↑段↑ 基础限制：第1/2段豁免、A/B、参考段锚后。"""
from __future__ import annotations

import numpy as np

from tas.engine.condition import _new_group_restriction


def _anchor():
    # 当前向上，且最近一次由下转上在 index=1。
    return np.array([-1, 1, 1], dtype=float)


def test_first_up_segment_is_exempt():
    dirs = np.array([1, 1, -1, -1, 1, 1], dtype=float)
    result = _new_group_restriction(_anchor(), dirs, np.array([0, 0, 0, 0, 0, 0], dtype=float), None)
    assert result["ok"] is True
    assert result["ordinal"] == 2


def test_non_first_a_b_pass():
    dirs = np.array([-1, -1, 1, 1, -1, -1, 1, 1, -1, -1, 1, 1], dtype=float)
    sumdev = np.array([0, 0, 1, 2, 0, 0, 3, 5, 0, 0, 0, 0], dtype=float)
    lows = np.array([10, 10, 10, 10, 8, 8, 9, 9, 9.5, 9.5, 9.5, 9.5], dtype=float)
    result = _new_group_restriction(_anchor(), dirs, sumdev, lows)
    assert result["ok"] is True
    assert result["ordinal"] == 3
    assert result["sum_up1"] == 5
    assert result["sum_up2"] == 2
    assert result["low_down1"] == 9.5
    assert result["low_down2"] == 8


def test_non_first_a_must_be_strictly_higher():
    dirs = np.array([-1, -1, 1, 1, -1, -1, 1, 1, -1, -1, 1, 1], dtype=float)
    sumdev = np.array([0, 0, 1, 5, 0, 0, 3, 5, 0, 0, 0, 0], dtype=float)
    lows = np.array([10, 10, 10, 10, 8, 8, 9, 9, 9.5, 9.5, 9.5, 9.5], dtype=float)
    result = _new_group_restriction(_anchor(), dirs, sumdev, lows)
    assert result["ok"] is False
    assert result["reason"] == "A_not_higher"


def test_non_first_b_must_be_strictly_higher():
    dirs = np.array([-1, -1, 1, 1, -1, -1, 1, 1, -1, -1, 1, 1], dtype=float)
    sumdev = np.array([0, 0, 1, 2, 0, 0, 3, 5, 0, 0, 0, 0], dtype=float)
    lows = np.array([10, 10, 10, 10, 8, 8, 9, 9, 8.0, 8.0, 8.0, 8.0], dtype=float)
    result = _new_group_restriction(_anchor(), dirs, sumdev, lows)
    assert result["ok"] is False
    assert result["reason"] == "B_not_higher"


def test_missing_low_fails_closed():
    dirs = np.array([-1, -1, 1, 1, -1, -1, 1, 1, -1, -1, 1, 1], dtype=float)
    sumdev = np.array([0, 0, 1, 2, 0, 0, 3, 5, 0, 0, 0, 0], dtype=float)
    result = _new_group_restriction(_anchor(), dirs, sumdev, None)
    assert result["ok"] is False
    assert result["reason"] == "missing_low"


def test_reference_segment_starting_before_anchor_is_rejected():
    # 64N anchor turns up at index 5; the prior 16N up segment 2..5 started before it.
    anchor = np.array([-1, -1, -1, -1, -1, 1, 1, 1, 1, 1, 1, 1, 1, 1], dtype=float)
    dirs = np.array([-1, -1, 1, 1, 1, 1, -1, -1, 1, 1, -1, -1, 1, 1], dtype=float)
    sumdev = np.array([0, 0, 1, 2, 0, 0, 0, 0, 3, 5, 0, 0, 0, 0], dtype=float)
    lows = np.array([10, 10, 9, 9, 9, 9, 8, 8, 9, 9, 9.5, 9.5, 9.5, 9.5], dtype=float)
    result = _new_group_restriction(anchor, dirs, sumdev, lows)
    assert result["ok"] is False
    assert result["reason"] == "reference_before_anchor"
