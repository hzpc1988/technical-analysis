"""条件1快速求值：三组的「势上 + 段下 + 新 DBL 规则」。

新 DBL 规则（第1/2/3组）：

    64N/128N/256N 势向上
    AND 32N/64N/128N 次势向上
    AND 16N/32N/64N 段向下
    AND (
        当根小级别方向向下
        AND (
            (大级别方向向下 AND 当根大级别DBL AND 当根小级别DBL)
            OR
            (大级别方向向上 AND 前一个向下笔最后一根K线的大级别DBL)
        )
    )

对应：
- 第1组：4N 是笔，1N 是分型，DBL_4N / DBL_1N；
- 第2组：8N 是笔，2N 是分型，DBL_8N / DBL_2N；
- 第3组：16N 是笔，4N 是分型，DBL_16N / DBL_4N。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple

import numpy as np

from .divergence import DivergenceConfig, series as divergence_series
from .fenxingbiduanshi import direction, lines_by_base
from .ma_alignment import AlignmentConfig, series as alignment_series

#: 三组 → 该组的 (势基准, 段基准)；笔背离档位固定为子层笔/父层段。
GROUP_SPECS: Tuple[Tuple[str, str, int, int], ...] = (
    ("第1组", "第1组（默认/标准组）", 64, 16),
    ("第2组", "第2组（2倍组）", 128, 32),
    ("第3组", "第3组（4倍组）", 256, 64),
)
DBL_LEVELS: Tuple[Tuple[str, str, str], ...] = (
    ("DBL_4N", "4N", "16N"),
    ("DBL_8N", "8N", "32N"),
    ("DBL_16N", "16N", "64N"),
)
#: 三组新增的且条件：(高均线多头, 低均线向上, 低均线多头)
EXTRA_SPECS: Tuple[Tuple[str, int, int], ...] = (
    ("第1组", 64, 32),
    ("第2组", 128, 64),
    ("第3组", 256, 128),
)
#: 新 DBL 规则：(组, 大笔方向基准, 小分型方向基准, 大笔DBL, 小分型DBL)
DBL_RULE_SPECS: Tuple[Tuple[str, int, int, str, str], ...] = (
    ("第1组", 4, 1, "DBL_4N", "DBL_1N"),
    ("第2组", 8, 2, "DBL_8N", "DBL_2N"),
    ("第3组", 16, 4, "DBL_16N", "DBL_4N"),
)


def _last_down_bar_before_up(direction_series: np.ndarray) -> int | None:
    """当前为大笔向上时，返回最近一次“向下笔最后一根”的位置。"""
    if len(direction_series) < 2 or int(direction_series[-1]) != 1:
        return None
    for i in range(len(direction_series) - 2, -1, -1):
        if int(direction_series[i]) == -1 and int(direction_series[i + 1]) == 1:
            return i
    return None


def evaluate_close(close: Iterable[float], N: float = 1.0) -> Dict[str, Any]:
    """对一份 close 序列给出条件1结果；不依赖完整 DimensionResult。"""
    arr = np.asarray(list(close), dtype=float)
    cfg = DivergenceConfig(
        directions=("bottom",),
        levels=DBL_LEVELS,
        top_levels=(),
        include_dev_reference=False,
        numerical="compensated",
        compare="sum",
    )
    dbl_series = divergence_series(arr, N=N, config=cfg)
    align_cfg = AlignmentConfig(bases=(32, 64, 128, 256), directions=("bull",))
    align_series = alignment_series(arr, N=N, config=align_cfg)
    dir_cache: Dict[int, np.ndarray] = {}
    extra_by_group = {group: (high, low) for group, high, low in EXTRA_SPECS}
    rule_by_group = {group: (big, small, big_dbl, small_dbl) for group, big, small, big_dbl, small_dbl in DBL_RULE_SPECS}

    def dir_series(base: int) -> np.ndarray:
        if base not in dir_cache:
            f, m, s = lines_by_base(arr, base, N=N)
            dir_cache[base] = direction(f, m, s)
        return dir_cache[base]

    def group_direction(base: int) -> int:
        series = dir_series(base)
        return int(series[-1]) if len(series) else 0

    def jx_active(base: int) -> bool:
        item = align_series.get(f"JX_{base}N") or {}
        active = item.get("active")
        return bool(active[-1]) if active is not None and len(active) else False

    details: Dict[str, Dict[str, Any]] = {}
    matched: List[str] = []
    for group, label, shi_base, duan_base in GROUP_SPECS:
        shi = group_direction(shi_base)
        duan = group_direction(duan_base)
        high, low = extra_by_group[group]
        jx_high = jx_active(high)
        low_up = group_direction(low) == 1
        jx_low = jx_active(low)
        extra_hit = bool(jx_high and low_up and jx_low)

        big_base, small_base, big_dbl_name, small_dbl_name = rule_by_group[group]
        big_dir = group_direction(big_base)
        small_dir = group_direction(small_base)
        big_active_series = (dbl_series.get(big_dbl_name) or {}).get("active")
        small_active_series = (dbl_series.get(small_dbl_name) or {}).get("active")
        big_dbl_now = bool(big_active_series[-1]) if big_active_series is not None and len(big_active_series) else False
        small_dbl_now = bool(small_active_series[-1]) if small_active_series is not None and len(small_active_series) else False
        turn_bar = _last_down_bar_before_up(dir_series(big_base)) if big_dir == 1 else None
        turn_dbl = bool(big_active_series[turn_bar]) if (turn_bar is not None and big_active_series is not None and turn_bar < len(big_active_series)) else False

        if small_dir == -1 and big_dir == -1:
            dbl_hit = bool(big_dbl_now and small_dbl_now)
        elif small_dir == -1 and big_dir == 1:
            dbl_hit = bool(turn_dbl)
        else:
            dbl_hit = False

        hit = bool(shi == 1 and duan == -1 and dbl_hit and extra_hit)
        details[group] = {
            "group_label": label,
            "势方向": shi,
            "段方向": duan,
            "shi_up": shi == 1,
            "duan_down": duan == -1,
            "dbL_level": big_dbl_name,
            "dbL_active": big_dbl_now,
            "dbL_hit": dbl_hit,
            "big_base": big_base,
            "small_base": small_base,
            "big_dir": big_dir,
            "small_dir": small_dir,
            "big_dbl_now": big_dbl_now,
            "small_dbl_now": small_dbl_now,
            "turn_bar": turn_bar,
            "turn_dbl": turn_dbl,
            "jx_high": jx_high,
            "low_base": low,
            "low_up": low_up,
            "jx_low": jx_low,
            "extra_hit": extra_hit,
            "hit": hit,
        }
        if hit:
            matched.append(group)
    return {"any": bool(matched), "matched_groups": matched, "groups": details}


__all__ = ["DBL_LEVELS", "DBL_RULE_SPECS", "EXTRA_SPECS", "GROUP_SPECS", "evaluate_close"]
