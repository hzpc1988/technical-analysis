"""势↑段↓ 非首段向下限制：直接测 A/B 状态机。"""
from __future__ import annotations

import numpy as np

from tas.engine.condition import _old_group_restriction, _up_start_confirmed


def test_first_small_down_is_exempt():
    dirs = np.array([1, -1, -1, -1], dtype=float)
    result = _old_group_restriction(dirs, 0, np.array([0, 1, 2, 3], dtype=float), np.array([10, 9, 8, 8], dtype=float))
    assert result["ok"] is True
    assert result["is_first"] is True


def test_non_first_a_b_pass():
    dirs = np.array([1, 1, 1, -1, -1, 1, 1, -1], dtype=float)
    sumdev = np.array([0, 1, 2, 0, 0, 3, 5, 0], dtype=float)
    lows = np.array([10, 10, 10, 8, 8, 9, 9, 9.5], dtype=float)
    result = _old_group_restriction(dirs, -1, sumdev, lows)
    assert result["ok"] is True
    assert result["is_first"] is False
    assert result["sum_up1"] == 5
    assert result["sum_up2"] == 2
    assert result["low_current"] == 9.5
    assert result["low_prev"] == 8


def test_non_first_a_must_be_strictly_higher():
    dirs = np.array([1, 1, 1, -1, -1, 1, 1, -1], dtype=float)
    sumdev = np.array([0, 1, 5, 0, 0, 3, 5, 0], dtype=float)
    lows = np.array([10, 10, 10, 8, 8, 9, 9, 9.5], dtype=float)
    result = _old_group_restriction(dirs, -1, sumdev, lows)
    assert result["ok"] is False
    assert result["reason"] == "A_not_higher"


def test_non_first_b_must_be_strictly_higher():
    dirs = np.array([1, 1, 1, -1, -1, 1, 1, -1], dtype=float)
    sumdev = np.array([0, 1, 2, 0, 0, 3, 5, 0], dtype=float)
    lows = np.array([10, 10, 10, 8, 8, 9, 9, 8.0], dtype=float)
    result = _old_group_restriction(dirs, -1, sumdev, lows)
    assert result["ok"] is False
    assert result["reason"] == "B_not_higher"


def test_old_reference_can_precede_anchor():
    dirs = np.array([1, 1, 1, -1, -1, 1, 1, -1], dtype=float)
    sumdev = np.array([0, 2, 3, 0, 0, 4, 5, 0], dtype=float)
    lows = np.array([10, 10, 10, 8, 8, 9, 9, 9.5], dtype=float)
    result = _old_group_restriction(dirs, 2, sumdev, lows)
    assert result["ok"] is True


def test_missing_low_fails_closed():
    dirs = np.array([1, 1, 1, -1, -1, 1, 1, -1], dtype=float)
    sumdev = np.array([0, 1, 2, 0, 0, 3, 5, 0], dtype=float)
    result = _old_group_restriction(dirs, -1, sumdev, None)
    assert result["ok"] is False
    assert result["reason"] == "missing_low"


def test_data_start_already_up_uses_first_valid_anchor():
    assert _up_start_confirmed(np.array([1, 1, 1], dtype=float)) == 0
