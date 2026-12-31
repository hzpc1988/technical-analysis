"""全期双查：15 个点全部可比且在容差内才算一致，缺值不能冒充一致。"""
from __future__ import annotations

from scripts.fin_validation import (
    DEFAULT_TOLERANCE,
    SINGLE_DATES,
    TTM_DATES,
    compare_candidate,
)


ALL_PERIODS = (
    "2023-12-31", "2024-03-31", "2024-06-30", "2024-09-30",
    "2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30",
    "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30",
)


def _example(code: str = "600000", scale: float = 1.0):
    """构造与东财完全同值的 TDX 候选，返回 candidate、east。"""
    cumulative = {date: (i + 10) * 100_000_000.0 * scale for i, date in enumerate(ALL_PERIODS)}
    east = {date: {code: {"deduct": value}} for date, value in cumulative.items()}

    def previous(date: str):
        return {
            "2023-12-31": None,
            "2024-03-31": "2023-12-31",
            "2024-06-30": "2024-03-31",
            "2024-09-30": "2024-06-30",
            "2024-12-31": "2024-09-30",
            "2025-03-31": "2024-12-31",
            "2025-06-30": "2025-03-31",
            "2025-09-30": "2025-06-30",
            "2025-12-31": "2025-09-30",
            "2026-03-31": "2025-12-31",
            "2026-06-30": "2026-03-31",
            "2026-09-30": "2026-06-30",
        }[date]

    def single(date: str) -> float:
        if date.endswith("03-31"):
            return cumulative[date]
        prev = previous(date)
        return cumulative[date] - cumulative[prev]

    def ttm(date: str) -> float:
        if date.endswith("12-31"):
            return cumulative[date]
        year = int(date[:4])
        return cumulative[date] + cumulative[f"{year - 1}-12-31"] - cumulative[f"{year - 1}-{date[5:]}"]

    candidate = {
        "symbol": f"sh{code}",
        "code": code,
        "ttm": [ttm(date) / 1e4 for date in TTM_DATES],
        "single": [single(date) for date in SINGLE_DATES],
    }
    return candidate, east


def test_all_fifteen_points_compared_and_consistent():
    candidate, east = _example()
    result = compare_candidate(candidate, east, tolerance=DEFAULT_TOLERANCE)
    assert result["consistent"] is True
    assert result["status"] == "一致"
    assert result["compared_ttm"] == 8
    assert result["compared_single"] == 7
    assert result["ttm_diffs"] == result["single_diffs"] == []
    assert result["ttm_missing"] == result["single_missing"] == []


def test_any_point_over_tolerance_is_a_difference():
    candidate, east = _example()
    candidate["ttm"][5] *= 1.01
    result = compare_candidate(candidate, east)
    assert result["consistent"] is False
    assert result["status"] == "有差异"
    assert [item["date"] for item in result["ttm_diffs"]] == [TTM_DATES[5]]


def test_missing_east_period_is_incomplete_not_consistent():
    candidate, east = _example()
    del east["2024-03-31"]
    result = compare_candidate(candidate, east)
    assert result["consistent"] is False
    assert result["status"] == "覆盖不完整"
    assert result["ttm_missing"] == ["2025-03-31"]
    assert result["compared_ttm"] == 7
