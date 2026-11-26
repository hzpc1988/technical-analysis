"""条件1快速求值：只算「三组任一 势上+段下+笔背离」，不跑完整维度。

完整维度会同时算力度、均线多头、所有背离档位、报告证据；条件扫描只需要：
- 三组各自的势/段方向（6 个方向序列的最后一根）；
- 三个笔背离档位（DBL_4N/DBL_8N/DBL_16N）当根 active。

这样避免重复计算 strength/MA/无关背离档位，结果与完整维度同口径：
方向来自同一 ``lines_by_base`` + ``direction``，DBL 来自同一 ``divergence.series``。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple

import numpy as np

from .divergence import DivergenceConfig, series as divergence_series
from .fenxingbiduanshi import direction, lines_by_base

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
    dir_cache: Dict[int, np.ndarray] = {}

    def group_direction(base: int) -> int:
        if base not in dir_cache:
            f, m, s = lines_by_base(arr, base, N=N)
            dir_cache[base] = direction(f, m, s)
        return int(dir_cache[base][-1]) if len(arr) else 0

    details: Dict[str, Dict[str, Any]] = {}
    matched: List[str] = []
    for group, label, shi_base, duan_base in GROUP_SPECS:
        shi = group_direction(shi_base)
        duan = group_direction(duan_base)
        dbl_name = f"DBL_{duan_base // 4}N"  # 笔 = 段基准 / 4
        item = dbl_series.get(dbl_name, {})
        dbl_active = bool(item.get("active")[-1]) if len(item.get("active", [])) else False
        hit = bool(shi == 1 and duan == -1 and dbl_active)
        details[group] = {
            "group_label": label,
            "势方向": shi,
            "段方向": duan,
            "shi_up": shi == 1,
            "duan_down": duan == -1,
            "dbL_level": dbl_name,
            "dbL_active": dbl_active,
            "hit": hit,
        }
        if hit:
            matched.append(group)
    return {"any": bool(matched), "matched_groups": matched, "groups": details}


__all__ = ["DBL_LEVELS", "GROUP_SPECS", "evaluate_close"]
