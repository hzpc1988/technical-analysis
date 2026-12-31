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

原三组「势↑段↓」另有基础限制：当前16N/32N/64N向下若已不是锚级别向上以来第一段，则要求前两段同级别向上的段末 SUM_DEV 抬高、当前向下段低点高于前一次向下段低点；不满足或数据不足不通过。

新增「势上段上向下笔」：
- 新第1组：64N/32N/16N 均向上，4N 为笔，1N 为分型；
- 新第2组：128N/64N/32N 均向上，8N 为笔，2N 为分型；
- 新第3组：256N/128N/64N 均向上，16N 为笔，4N 为分型；
- 情形1：大笔向下 + 锚级别向上以来第一次大笔向下过程中 + 当根小级别 DBL；
- 情形2：大笔向上 + 前一个大笔向下是锚级别向上以来第一次 + 小级别向下 + 大笔向上以来第一次小级别向下过程中，不需要 DBL。
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Tuple

import numpy as np

from .divergence import DivergenceConfig, series as divergence_series
from .fenxingbiduanshi import dev_series, direction, lines_by_base
from .ma_alignment import AlignmentConfig, series as alignment_series

#: 三组 → 该组的 (势基准, 段基准)；笔背离档位固定为低级别笔/高级别段。
GROUP_SPECS: Tuple[Tuple[str, str, int, int], ...] = (
    ("第1组", "第1组（默认/标准组）", 64, 16),
    ("第2组", "第2组（2倍组）", 128, 32),
    ("第3组", "第3组（4倍组）", 256, 64),
)
DBL_LEVELS: Tuple[Tuple[str, str, str], ...] = (
    ("DBL_1N", "1N", "4N"),
    ("DBL_2N", "2N", "8N"),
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
#: 新增技术条件「势上段上向下笔」：三位均线向上；情形1/2 见定义文档。
NEW_GROUP_SPECS: Tuple[Tuple[str, str, int, int, int], ...] = (
    ("新第1组", "新第1组（势上段上向下笔）", 64, 32, 16),
    ("新第2组", "新第2组（势上段上向下笔）", 128, 64, 32),
    ("新第3组", "新第3组（势上段上向下笔）", 256, 128, 64),
)
NEW_RULE_SPECS: Tuple[Tuple[str, int, int, str, str], ...] = (
    ("新第1组", 4, 1, "DBL_4N", "DBL_1N"),
    ("新第2组", 8, 2, "DBL_8N", "DBL_2N"),
    ("新第3组", 16, 4, "DBL_16N", "DBL_4N"),
)

#: 各组高档 JX 的慢线长度是 4×高档；再加 2 根方向预热。
def minimum_bars_for_base(base: int, N: float = 1.0) -> int:
    return int(math.ceil(4 * base * N)) + 2


MIN_BARS_FOR_GROUP_1 = minimum_bars_for_base(64)    # 258
MIN_BARS_FOR_GROUP_2 = minimum_bars_for_base(128)   # 514
MIN_BARS_FOR_GROUP_3 = minimum_bars_for_base(256)   # 1026
MIN_BARS_FOR_ANY_GROUP = MIN_BARS_FOR_GROUP_1
MIN_BARS_FOR_ALL_GROUPS = MIN_BARS_FOR_GROUP_3


def _last_down_bar_before_up(direction_series: np.ndarray) -> int | None:
    """当前为大笔向上时，返回最近一次“向下笔最后一根”的位置。"""
    if len(direction_series) < 2 or int(direction_series[-1]) != 1:
        return None
    for i in range(len(direction_series) - 2, -1, -1):
        if int(direction_series[i]) == -1 and int(direction_series[i + 1]) == 1:
            return i
    return None


def _up_start(direction_series: np.ndarray) -> int | None:
    """当前向上笔的起点：最近一次由下转上后的起点 K 线；无转向上则取首个向上 K 线。"""
    if len(direction_series) == 0 or int(direction_series[-1]) != 1:
        return None
    for i in range(len(direction_series) - 2, -1, -1):
        if int(direction_series[i]) == -1 and int(direction_series[i + 1]) == 1:
            return i + 1
    for i, value in enumerate(direction_series):
        if int(value) == 1:
            return i
    return None


def _first_down_episode(direction_series: np.ndarray, start: int | None) -> tuple[int | None, int | None]:
    """返回从 start 起第一段向下的 (起始, 结束)；结束为第一个不再向下的位置。"""
    if start is None:
        return None, None
    begin = None
    for i in range(max(0, start), len(direction_series)):
        if int(direction_series[i]) == -1:
            begin = i
            break
    if begin is None:
        return None, None
    end = None
    for i in range(begin + 1, len(direction_series)):
        if int(direction_series[i]) != -1:
            end = i
            break
    return begin, end


def _down_start(direction_series: np.ndarray, end: int | None) -> int | None:
    """给定向下段末端，返回该向下段起点。"""
    if end is None or end < 0 or int(direction_series[end]) != -1:
        return None
    i = end
    while i > 0 and int(direction_series[i - 1]) == -1:
        i -= 1
    return i


def _up_start_confirmed(direction_series: np.ndarray) -> int | None:
    """本轮向上起点：优先最近一次由下转上；若数据开始时已经向上，取首个向上根。"""
    if len(direction_series) == 0 or int(direction_series[-1]) != 1:
        return None
    for i in range(len(direction_series) - 2, -1, -1):
        if int(direction_series[i]) == -1 and int(direction_series[i + 1]) == 1:
            return i + 1
    for i, value in enumerate(direction_series):
        if int(value) == 1:
            return i
    return None


def _up_start_at(direction_series: np.ndarray, end: int | None) -> int | None:
    """指定向下段末端之前那一段向上段的起点。"""
    if end is None or end < 0 or int(direction_series[end]) != 1:
        return None
    i = end
    while i > 0 and int(direction_series[i - 1]) == 1:
        i -= 1
    return i


def _segments(direction_series: np.ndarray) -> list[tuple[int, int, int]]:
    """把方向序列切成极大连续同向段，返回 (start, end, direction)。"""
    out: list[tuple[int, int, int]] = []
    start = 0
    current = int(direction_series[0]) if len(direction_series) else 0
    for i in range(1, len(direction_series)):
        value = int(direction_series[i])
        if value != current:
            if current in (-1, 1):
                out.append((start, i - 1, current))
            start = i
            current = value
    if current in (-1, 1):
        out.append((start, len(direction_series) - 1, current))
    return out


def _new_group_restriction(
    anchor_dirs: np.ndarray,
    segment_dirs: np.ndarray,
    sumdev: np.ndarray,
    low_arr: np.ndarray | None,
) -> Dict[str, Any]:
    """势↑段↑ 基础限制：第1/2段向上豁免，否则比较前两段向上和前两段向下。"""
    result: Dict[str, Any] = {
        "ok": False, "reason": "", "ordinal": 0, "is_first_or_second": False,
        "current_start": None, "current_end": None,
        "up1_start": None, "up1_end": None, "up2_start": None, "up2_end": None,
        "down1_start": None, "down1_end": None, "down2_start": None, "down2_end": None,
        "sum_up1": None, "sum_up2": None, "low_down1": None, "low_down2": None,
    }
    n = len(segment_dirs)
    if n == 0 or int(segment_dirs[-1]) != 1:
        result["reason"] = "missing_current_up"
        return result
    anchor_start = _up_start_confirmed(anchor_dirs)
    if anchor_start is None:
        result["reason"] = "missing_anchor"
        return result
    segments = _segments(segment_dirs)
    current = next((s for s in segments if s[0] <= n - 1 <= s[1]), None)
    if current is None or current[2] != 1:
        result["reason"] = "missing_current_up"
        return result
    result.update(current_start=current[0], current_end=current[1])

    # 当前向上段是64N/128N/256N向上以来的第几段；含锚点的段算第1段。
    ups = [s for s in segments if s[2] == 1]
    if current[0] <= anchor_start <= current[1]:
        ordinal = 1
    else:
        ordinal = sum(1 for s in ups if s[1] >= anchor_start and s[1] <= current[1])
    result["ordinal"] = ordinal
    if ordinal <= 2:
        result.update(ok=True, is_first_or_second=True)
        return result

    prior_ups = [s for s in ups if s[1] < current[0]]
    prior_downs = [s for s in segments if s[2] == -1 and s[1] < current[0]]
    if len(prior_ups) < 2 or len(prior_downs) < 2:
        result["reason"] = "missing_reference_segment"
        return result
    u2, u1 = prior_ups[-2], prior_ups[-1]
    d2, d1 = prior_downs[-2], prior_downs[-1]
    result.update(
        up1_start=u1[0], up1_end=u1[1], up2_start=u2[0], up2_end=u2[1],
        down1_start=d1[0], down1_end=d1[1], down2_start=d2[0], down2_end=d2[1],
    )
    # 参考段必须整段位于锚点之后：只要有一段起点早于锚点，就不算锚后参考段。
    if any(s[0] < anchor_start for s in (u1, u2, d1, d2)):
        result["reason"] = "reference_before_anchor"
        return result

    sum_up1 = float(sumdev[u1[1]]) if u1[1] < len(sumdev) else None
    sum_up2 = float(sumdev[u2[1]]) if u2[1] < len(sumdev) else None
    result.update(sum_up1=sum_up1, sum_up2=sum_up2)
    if not (sum_up1 is not None and sum_up2 is not None and np.isfinite(sum_up1) and np.isfinite(sum_up2)):
        result["reason"] = "missing_sum_dev"
        return result
    if not (sum_up1 > sum_up2):
        result["reason"] = "A_not_higher"
        return result
    if low_arr is None:
        result["reason"] = "missing_low"
        return result
    low1 = low_arr[d1[0]:d1[1] + 1]
    low2 = low_arr[d2[0]:d2[1] + 1]
    if not (
        len(low1) and len(low2)
        and np.isfinite(low1).all() and np.isfinite(low2).all()
    ):
        result["reason"] = "missing_low"
        return result
    low_down1 = float(np.min(low1))
    low_down2 = float(np.min(low2))
    result.update(low_down1=low_down1, low_down2=low_down2)
    if not (low_down1 > low_down2):
        result["reason"] = "B_not_higher"
        return result
    result["ok"] = True
    return result


def _old_group_restriction(
    small_dirs: np.ndarray,
    anchor_start: int | None,
    sumdev: np.ndarray,
    low_arr: np.ndarray | None,
) -> Dict[str, Any]:
    """势↑段↓ 非首段向下的 A/B 限制；所有输入均截至当前。"""
    n = len(small_dirs)
    result: Dict[str, Any] = {
        "ok": False, "reason": "", "is_first": False,
        "current_down_start": None, "up1_start": None, "up1_end": None,
        "prev_down_start": None, "prev_down_end": None,
        "up2_start": None, "up2_end": None,
        "sum_up1": None, "sum_up2": None,
        "low_current": None, "low_prev": None,
    }
    if n == 0 or int(small_dirs[-1]) != -1:
        result["reason"] = "missing_current_down"
        return result
    if anchor_start is None:
        result["reason"] = "missing_anchor"
        return result
    first_start, first_end = _first_down_episode(small_dirs, anchor_start)
    if first_start is not None and n - 1 >= first_start and (first_end is None or n - 1 < first_end):
        result.update(ok=True, is_first=True)
        return result

    current_down_start = _down_start(small_dirs, n - 1)
    result["current_down_start"] = current_down_start
    if current_down_start is None:
        result["reason"] = "missing_current_down"
        return result

    up1_end = current_down_start - 1
    up1_start = _up_start_at(small_dirs, up1_end)
    result.update(up1_start=up1_start, up1_end=up1_end)
    if up1_start is None:
        result["reason"] = "missing_reference_segment"
        return result

    prev_down_end = up1_start - 1
    prev_down_start = _down_start(small_dirs, prev_down_end)
    result.update(prev_down_start=prev_down_start, prev_down_end=prev_down_end)
    if prev_down_start is None:
        result["reason"] = "missing_prev_down"
        return result

    up2_end = prev_down_start - 1
    up2_start = _up_start_at(small_dirs, up2_end)
    result.update(up2_start=up2_start, up2_end=up2_end)
    if up2_start is None:
        result["reason"] = "missing_reference_segment"
        return result

    sum_up1 = float(sumdev[up1_end]) if up1_end < len(sumdev) else None
    sum_up2 = float(sumdev[up2_end]) if up2_end < len(sumdev) else None
    result.update(sum_up1=sum_up1, sum_up2=sum_up2)
    if not (sum_up1 is not None and sum_up2 is not None and np.isfinite(sum_up1) and np.isfinite(sum_up2)):
        result["reason"] = "missing_sum_dev"
        return result
    if not (sum_up1 > sum_up2):
        result["reason"] = "A_not_higher"
        return result
    if low_arr is None:
        result["reason"] = "missing_low"
        return result

    current_low = low_arr[current_down_start:n]
    prev_low = low_arr[prev_down_start:prev_down_end + 1]
    if not (
        len(current_low) and len(prev_low)
        and np.isfinite(current_low).all() and np.isfinite(prev_low).all()
    ):
        result["reason"] = "missing_low"
        return result
    low_current = float(np.min(current_low))
    low_prev = float(np.min(prev_low))
    result.update(low_current=low_current, low_prev=low_prev)
    if not (low_current > low_prev):
        result["reason"] = "B_not_higher"
        return result

    result["ok"] = True
    return result


def evaluate_close(close: Iterable[float], N: float = 1.0, low: Iterable[float] | None = None) -> Dict[str, Any]:
    """对一份 close/low 序列给出条件1结果；不依赖完整 DimensionResult。"""
    arr = np.asarray(list(close), dtype=float)
    low_arr = np.asarray(list(low), dtype=float) if low is not None else None
    all_groups_minimum = minimum_bars_for_base(256, N)
    any_group_minimum = minimum_bars_for_base(64, N)
    if low_arr is not None and len(low_arr) != len(arr):
        raise ValueError("low 与 close 长度不一致")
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
    sumdev_cache: Dict[int, np.ndarray] = {}
    extra_by_group = {group: (high, low) for group, high, low in EXTRA_SPECS}
    rule_by_group = {group: (big, small, big_dbl, small_dbl) for group, big, small, big_dbl, small_dbl in DBL_RULE_SPECS}

    def dir_series(base: int) -> np.ndarray:
        if base not in dir_cache:
            f, m, s = lines_by_base(arr, base, N=N)
            dir_cache[base] = direction(f, m, s)
        return dir_cache[base]

    def sumdev_series(base: int) -> np.ndarray:
        if base not in sumdev_cache:
            f, m, s = lines_by_base(arr, base, N=N)
            d = direction(f, m, s)
            sumdev_cache[base] = np.asarray(dev_series(f, m, s, d)["SUM_DEV"], dtype=float)
        return sumdev_cache[base]

    def group_direction(base: int) -> int:
        series = dir_series(base)
        return int(series[-1]) if len(series) else 0

    def jx_active(base: int) -> bool:
        if len(arr) < minimum_bars_for_base(base, N):
            return False
        item = align_series.get(f"JX_{base}N") or {}
        active = item.get("active")
        return bool(active[-1]) if active is not None and len(active) else False

    details: Dict[str, Dict[str, Any]] = {}
    matched: List[str] = []
    for group, label, shi_base, duan_base in GROUP_SPECS:
        group_min_bars = minimum_bars_for_base(shi_base, N)
        group_history_ok = len(arr) >= group_min_bars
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
        up_start = _up_start(dir_series(big_base)) if big_dir == 1 else None
        first_start, first_end = _first_down_episode(dir_series(small_base), up_start) if big_dir == 1 else (None, None)
        # 当前必须仍处于这次向下过程。
        first_down_ok = bool(
            first_start is not None
            and small_dir == -1
            and (first_end is None or len(arr) - 1 < first_end)
        )

        # 势↑段↓ 新增基础限制：当前小级别向下不是本轮大级别向上以来第一次时，
        # 要求前两段小级别向上的段末 SUM_DEV 抬高，且本次向下低点高于前一次向下。
        anchor_up_start = _up_start_confirmed(dir_series(shi_base)) if shi == 1 else None
        # 限制作用于段级别（16N/32N/64N），不是 DBL 的 1N/2N/4N。
        restriction = _old_group_restriction(
            dir_series(duan_base), anchor_up_start, sumdev_series(duan_base), low_arr,
        )
        restriction_ok = bool(restriction["ok"])
        restriction_reason = str(restriction["reason"] or "")
        is_first_small = bool(restriction["is_first"])
        current_down_start = restriction["current_down_start"]
        up1_start = restriction["up1_start"]
        up1_end = restriction["up1_end"]
        prev_down_start = restriction["prev_down_start"]
        prev_down_end = restriction["prev_down_end"]
        up2_start = restriction["up2_start"]
        up2_end = restriction["up2_end"]
        sum_up1 = restriction["sum_up1"]
        sum_up2 = restriction["sum_up2"]
        low_current = restriction["low_current"]
        low_prev = restriction["low_prev"]

        if small_dir == -1 and big_dir == -1:
            dbl_hit = bool(big_dbl_now and small_dbl_now)
        elif small_dir == -1 and big_dir == 1:
            dbl_hit = bool(turn_dbl and first_down_ok)
        else:
            dbl_hit = False

        hit = bool(group_history_ok and shi == 1 and duan == -1 and dbl_hit and extra_hit and restriction_ok)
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
            "up_start": up_start,
            "first_down_start": first_start,
            "first_down_end": first_end,
            "first_down_ok": first_down_ok,
            "restriction_ok": restriction_ok,
            "restriction_segment_base": duan_base,
            "restriction_reason": restriction_reason,
            "is_first_small": is_first_small,
            "monitor_up1_start": up1_start,
            "monitor_up1_end": up1_end,
            "monitor_prev_down_start": prev_down_start,
            "monitor_prev_down_end": prev_down_end,
            "monitor_up2_start": up2_start,
            "monitor_up2_end": up2_end,
            "sum_up1": sum_up1,
            "sum_up2": sum_up2,
            "low_current": low_current,
            "low_prev": low_prev,
            "jx_high": jx_high,
            "low_base": low,
            "low_up": low_up,
            "jx_low": jx_low,
            "extra_hit": extra_hit,
            "min_bars": group_min_bars,
            "history_ok": group_history_ok,
            "hit": hit,
        }
        if hit:
            matched.append(group)

    new_extra_by_group = {group: (high, low, anchor) for group, _, high, low, anchor in NEW_GROUP_SPECS}
    new_rule_by_group = {group: (big, small, big_dbl, small_dbl) for group, big, small, big_dbl, small_dbl in NEW_RULE_SPECS}
    new_details: Dict[str, Dict[str, Any]] = {}
    new_matched: List[str] = []
    for group, label, high_base, low_base, anchor_base in NEW_GROUP_SPECS:
        group_min_bars = minimum_bars_for_base(high_base, N)
        group_history_ok = len(arr) >= group_min_bars
        high_dir = group_direction(high_base)
        low_dir = group_direction(low_base)
        anchor_dir = group_direction(anchor_base)
        jx_high = jx_active(high_base)
        jx_low = jx_active(low_base)
        base_hit = bool(high_dir == 1 and low_dir == 1 and anchor_dir == 1 and jx_high and jx_low)

        big_base, small_base, big_dbl_name, small_dbl_name = new_rule_by_group[group]
        big_dir = group_direction(big_base)
        small_dir = group_direction(small_base)
        big_active_series = (dbl_series.get(big_dbl_name) or {}).get("active")
        small_active_series = (dbl_series.get(small_dbl_name) or {}).get("active")
        big_dbl_now = bool(big_active_series[-1]) if big_active_series is not None and len(big_active_series) else False
        small_dbl_now = bool(small_active_series[-1]) if small_active_series is not None and len(small_active_series) else False

        anchor_up_start = _up_start(dir_series(anchor_base)) if anchor_dir == 1 else None
        first_big_start, first_big_end = _first_down_episode(dir_series(big_base), anchor_up_start) if anchor_up_start is not None else (None, None)
        big_first_ok = bool(
            first_big_start is not None
            and big_dir == -1
            and (first_big_end is None or len(arr) - 1 < first_big_end)
        )

        prev_big_end = _last_down_bar_before_up(dir_series(big_base)) if big_dir == 1 else None
        prev_big_start = _down_start(dir_series(big_base), prev_big_end)
        if prev_big_start is not None and anchor_up_start is not None:
            prev_big_start = max(prev_big_start, anchor_up_start)
        prev_is_first = bool(
            prev_big_start is not None
            and first_big_start is not None
            and prev_big_start == first_big_start
        )

        big_up_start = _up_start(dir_series(big_base)) if big_dir == 1 else None
        first_small_start, first_small_end = _first_down_episode(dir_series(small_base), big_up_start) if big_up_start is not None else (None, None)
        small_first_ok = bool(
            first_small_start is not None
            and small_dir == -1
            and (first_small_end is None or len(arr) - 1 < first_small_end)
        )

        case1_hit = bool(big_first_ok and small_dbl_now)
        case2_hit = bool(prev_is_first and small_first_ok)
        # 势↑段↑ 基础限制：当前16N/32N/64N向上第1/2段豁免，
        # 否则比较前两段同级别向上与前两段同级别向下的结构。
        new_restriction = _new_group_restriction(
            dir_series(high_base), dir_series(anchor_base), sumdev_series(anchor_base), low_arr,
        )
        restriction_ok = bool(new_restriction["ok"])
        restriction_reason = str(new_restriction["reason"] or "")
        hit = bool(group_history_ok and base_hit and (case1_hit or case2_hit) and restriction_ok)
        new_details[group] = {
            "group_label": label,
            "high_base": high_base,
            "low_base": low_base,
            "anchor_base": anchor_base,
            "high_dir": high_dir,
            "low_dir": low_dir,
            "anchor_dir": anchor_dir,
            "high_up": high_dir == 1,
            "low_up": low_dir == 1,
            "anchor_up": anchor_dir == 1,
            "jx_high": jx_high,
            "jx_low": jx_low,
            "base_hit": base_hit,
            "big_base": big_base,
            "small_base": small_base,
            "big_dir": big_dir,
            "small_dir": small_dir,
            "big_dbl_name": big_dbl_name,
            "small_dbl_name": small_dbl_name,
            "big_dbl_now": big_dbl_now,
            "small_dbl_now": small_dbl_now,
            "anchor_up_start": anchor_up_start,
            "first_big_start": first_big_start,
            "first_big_end": first_big_end,
            "first_big_ok": big_first_ok,
            "prev_big_start": prev_big_start,
            "prev_big_end": prev_big_end,
            "prev_is_first": prev_is_first,
            "big_up_start": big_up_start,
            "first_small_start": first_small_start,
            "first_small_end": first_small_end,
            "first_small_ok": small_first_ok,
            "case1_hit": case1_hit,
            "case2_hit": case2_hit,
            "case": "情形1" if case1_hit else ("情形2" if case2_hit else ""),
            "restriction_ok": restriction_ok,
            "restriction_reason": restriction_reason,
            "restriction_ordinal": new_restriction["ordinal"],
            "new_monitor": new_restriction,
            "min_bars": group_min_bars,
            "history_ok": group_history_ok,
            "hit": hit,
        }
        if hit:
            new_matched.append(group)

    return {
        "any": bool(matched or new_matched),
        "matched_groups": matched + new_matched,
        "groups": details,
        "new_any": bool(new_matched),
        "new_matched_groups": new_matched,
        "new_groups": new_details,
        "history_bars": len(arr),
        "all_groups_min_bars": all_groups_minimum,
        "all_groups_available": len(arr) >= all_groups_minimum,
        "any_group_min_bars": any_group_minimum,
        "any_group_available": len(arr) >= any_group_minimum,
    }


__all__ = [
    "DBL_LEVELS", "DBL_RULE_SPECS", "EXTRA_SPECS", "GROUP_SPECS",
    "NEW_GROUP_SPECS", "NEW_RULE_SPECS", "evaluate_close",
    "minimum_bars_for_base", "MIN_BARS_FOR_GROUP_1", "MIN_BARS_FOR_GROUP_2",
    "MIN_BARS_FOR_GROUP_3", "MIN_BARS_FOR_ANY_GROUP", "MIN_BARS_FOR_ALL_GROUPS",
]
