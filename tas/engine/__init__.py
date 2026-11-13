"""TAS 计算内核（L2）。

- ``indicators``：均线 `ma`；
- ``resample``：K 线合成 `to_bars`；
- ``fenxingbiduanshi``：均线组 / 方向 / 8 类 / 离差 / 分段（v10 基线逐行移植）；
- ``strength``：段级力度（段统计、力度读数、四层汇总）；
- ``audit``：三路互证与逐根检验（不参与生产，只复核生产）。

本层是纯函数层：不读文件、不联网、不打印，只用 numpy / pandas。
口径唯一依据是 `定义/分型笔段势-均线组-方向-力度.md`，接口契约见 `tas/engine/API.md`。
"""
from __future__ import annotations

from .fenxingbiduanshi import (
    GROUP_BASE,
    GROUP_ORDER,
    GROUP_SETS,
    GROUP_SPEC,
    REL_EPS,
    GroupState,
    analyze,
    class_series,
    dev_series,
    direction,
    direction_bar,
    level_readings,
    lines,
    lines_by_base,
    perm,
    resonance,
    segments,
    signs,
    state_name,
)
from .indicators import ma
from .resample import to_bars
from .strength import (
    DEFAULT_SPEC_VERSION,
    DEFAULT_STRENGTH_SPEC,
    SEGMENT_COLUMNS,
    segment_stats,
    strength_last,
    strength_profile,
)

__all__ = [
    # 指标 / 合成
    "ma",
    "to_bars",
    # 分型笔段势
    "GROUP_ORDER",
    "GROUP_BASE",
    "GROUP_SETS",
    "GROUP_SPEC",
    "REL_EPS",
    "GroupState",
    "lines_by_base",
    "lines",
    "signs",
    "direction",
    "direction_bar",
    "perm",
    "state_name",
    "dev_series",
    "analyze",
    "level_readings",
    "resonance",
    "class_series",
    "segments",
    # 力度
    "DEFAULT_STRENGTH_SPEC",
    "DEFAULT_SPEC_VERSION",
    "SEGMENT_COLUMNS",
    "segment_stats",
    "strength_last",
    "strength_profile",
]
