"""多档/双向背离的组合描述（confluence）——只描述，不产生买卖结论。

“组合判断”在甲方给出组合规则后才应变成条件；本模块只给结构化事实：
- 多少档命中、分别是哪些、最大档位是多少；
- 底/顶是否同时出现（mixed）、是否只出现一个方向；
- 与段/势方向、力度状态的上下文（有就带上，没有就留 None）。

**不做**：不设“≥2 档=买入”这类阈值，不输出建议；阈值属于甲方后续要求。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

LEVEL_BASE: Dict[str, int] = {
    "DBL_1N": 1, "DBL_2N": 2, "DBL_4N": 4, "DBL_8N": 8, "DBL_16N": 16,
    "TOP_1N": 1, "TOP_2N": 2, "TOP_4N": 4, "TOP_8N": 8, "TOP_16N": 16,
}


def _active_levels(divergences: Optional[Dict[str, Any]]) -> Tuple[List[str], List[str]]:
    levels = ((divergences or {}).get("levels") or {}) if isinstance(divergences, dict) else {}
    bottom: List[str] = []
    top: List[str] = []
    for name, item in levels.items():
        if not isinstance(item, dict) or not item.get("active"):
            continue
        (bottom if item.get("direction") == "bottom" else top).append(str(name))
    return sorted(bottom, key=lambda x: LEVEL_BASE.get(x, 999)), sorted(top, key=lambda x: LEVEL_BASE.get(x, 999))


def summarize(divergences: Optional[Dict[str, Any]], strength: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把背离读数压成组合描述；输入缺失时返回空事实，不猜。"""
    bottom, top = _active_levels(divergences)
    active = bottom + top
    max_bottom = max((LEVEL_BASE[name] for name in bottom), default=None)
    max_top = max((LEVEL_BASE[name] for name in top), default=None)
    if not active:
        direction_state = "none"
    elif bottom and top:
        direction_state = "mixed"
    elif bottom:
        direction_state = "bottom_only"
    else:
        direction_state = "top_only"

    context: Dict[str, Any] = {}
    if isinstance(strength, dict):
        levels = strength.get("levels") or {}
        seg = levels.get("段") or {}
        shi = levels.get("势") or {}
        context = {
            "resonance": strength.get("resonance"),
            "resonance_dir": strength.get("resonance_dir"),
            "seg_direction": seg.get("direction"),
            "seg_state": seg.get("state"),
            "shi_direction": shi.get("direction"),
            "shi_state": shi.get("state"),
        }

    return {
        "active_count": len(active),
        "bottom_count": len(bottom),
        "top_count": len(top),
        "bottom_levels": bottom,
        "top_levels": top,
        "max_bottom_base": max_bottom,
        "max_top_base": max_top,
        "direction_state": direction_state,
        "body_levels": [name for name in active if LEVEL_BASE.get(name, 0) <= 4],
        "major_levels": [name for name in active if LEVEL_BASE.get(name, 0) >= 8],
        "confluence": "none" if not active else ("single" if len(active) == 1 else "multi"),
        "context": context,
        "note": "只描述背离档位组合；不设阈值、不构成买卖建议。",
    }


__all__ = ["LEVEL_BASE", "summarize"]
