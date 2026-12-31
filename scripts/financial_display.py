"""把财务筛选原始数组换算成卡片/CSV 使用的亿元展示值。"""
from __future__ import annotations

from typing import Any, Iterable, List, Optional


def _values(raw: Iterable[Any] | None, size: int) -> List[Any]:
    out = list(raw or [])
    out += [None] * max(0, size - len(out))
    return out[:size]


def _num(value: Any, divisor: float) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value) / divisor
    except (TypeError, ValueError):
        return None


def display_ttm(raw: Iterable[Any] | None) -> List[Optional[float]]:
    """滚动近四季按从旧到新取4期，万元→亿元。"""
    values = _values(raw, 8)
    return [_num(values[index], 1e4) for index in (3, 2, 1, 0)]


def display_single(raw: Iterable[Any] | None, source: str) -> List[Optional[float]]:
    """单季按上年同期三季+最近三季取6期；TDX原始为元，东财加载后为万元。"""
    values = _values(raw, 7)
    divisor = 1e4 if "eastmoney" in str(source or "").lower() else 1e8
    return [_num(values[index], divisor) for index in (6, 5, 4, 2, 1, 0)]
