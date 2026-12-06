"""均线多头（JX）条件 —— 以参考通达信公式为基准，做更精准/通用/实用的实现。

参考公式（以 JX_32N 为例）::

    JX_32N := EVERY(MA1_32N>MA4_32N, BARSLAST(MA1_32N<MA4_32N))=1
          AND EVERY(MA2_32N>MA4_32N, BARSLAST(MA2_32N<MA4_32N))=1
          AND MA4_32N >= REF(MA4_32N, BARSLAST(MA2_32N<MA4_32N))

其中 MA1=B 周期均线、MA2=2B 周期均线、MA4=4B 周期均线（B=32/64/128/256）。
含义：快线持续在慢线上方、中线持续在慢线上方，且慢线现值不低于“中线最后一次
位于慢线下方那根”的慢线值。

**为什么不是照抄通达信解释器**：

1. 用“最后一次严格低于（空头为高于）之后整窗为真”实现 ``EVERY + BARSLAST``：
   从未出现过低于、数据起点已在多头、相等根、均线未形成都有明确处理；
2. 比较带可配置相对容差（默认 1e-12），避免均线浮点尾差把“相等”误判成多/空；
3. 第三项在“中线最后一次严格位于慢线下方”的**精确那根**取慢线值，而不是依赖
   ``BARSLAST`` 的近似语义；没有该事件时以首个慢线有效根为锚，避免把“数据起点”误当成确认信号；
4. 档位可配置（默认 32/64/128/256N），可加任意 B；输出逐档状态、区间起点/年龄、
   慢线参考值、最近事件，不只是当根布尔值；
5. 对称支持空头（镜像：价格取反后多头 == 原序列空头），并可用测试证明。

**边界**：只判断“均线多头/空头条件是否成立”，不判断买卖点，不含价格/成交量条件，
不构成投资建议。
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from .fenxingbiduanshi import lines_by_base

DEFAULT_BASES: Tuple[int, ...] = (32, 64, 128, 256)
DEFAULT_TOLERANCE = 1e-12


@dataclass(frozen=True)
class AlignmentConfig:
    """均线多头配置；变更会进入结果指纹。"""

    bases: Tuple[int, ...] = DEFAULT_BASES
    directions: Tuple[str, ...] = ("bull",)   # bull / bear；bear 为镜像扩展
    rel_eps: float = DEFAULT_TOLERANCE        # 比较容差（相对 max(|a|,|b|,1)）
    max_events: int = 5

    def __post_init__(self) -> None:
        if not self.bases or any(int(b) < 1 for b in self.bases):
            raise ValueError("bases 必须是正整数序列")
        for direction_name in self.directions:
            if direction_name not in ("bull", "bear"):
                raise ValueError(f"不支持的均线方向：{direction_name!r}（可选 bull/bear）")
        if self.rel_eps < 0:
            raise ValueError("rel_eps 不能为负")
        if self.max_events < 0:
            raise ValueError("max_events 不能为负")

    def fingerprint(self) -> str:
        payload = {"bases": list(self.bases), "directions": list(self.directions), "rel_eps": self.rel_eps}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


DEFAULT_CONFIG = AlignmentConfig()


# ---------------------------------------------------------------------------
# 比较与状态机
# ---------------------------------------------------------------------------
def _eps(a: float, b: float, rel_eps: float) -> float:
    return rel_eps * max(abs(a), abs(b), 1.0)


def gt(a: np.ndarray, b: np.ndarray, rel_eps: float) -> np.ndarray:
    """严格大于；NaN 比较为 False；容差内视为相等（False）。"""
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    finite = np.isfinite(a) & np.isfinite(b)
    out = np.zeros(a.size, dtype=bool)
    out[finite] = a[finite] - b[finite] > _eps_arr(a[finite], b[finite], rel_eps)
    return out


def lt(a: np.ndarray, b: np.ndarray, rel_eps: float) -> np.ndarray:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    finite = np.isfinite(a) & np.isfinite(b)
    out = np.zeros(a.size, dtype=bool)
    out[finite] = b[finite] - a[finite] > _eps_arr(a[finite], b[finite], rel_eps)
    return out


def ge(a: np.ndarray, b: np.ndarray, rel_eps: float) -> np.ndarray:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    finite = np.isfinite(a) & np.isfinite(b)
    out = np.zeros(a.size, dtype=bool)
    out[finite] = a[finite] >= b[finite] - _eps_arr(a[finite], b[finite], rel_eps)
    return out


def le(a: np.ndarray, b: np.ndarray, rel_eps: float) -> np.ndarray:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    finite = np.isfinite(a) & np.isfinite(b)
    out = np.zeros(a.size, dtype=bool)
    out[finite] = b[finite] >= a[finite] - _eps_arr(a[finite], b[finite], rel_eps)
    return out


def _eps_arr(a: np.ndarray, b: np.ndarray, rel_eps: float) -> np.ndarray:
    return rel_eps * np.maximum(np.maximum(np.abs(a), np.abs(b)), 1.0)


def episode_start(above: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """当前“严格上方”区间的起点。

    返回 ``(start, in_episode)``：
    - ``in_episode[i] = True`` 表示 i 在某个“持续 above”区间内（above[i] 为真）；
    - ``start[i]`` 是该区间第一根；若数据起点就在区间内，start=0 且
      ``started_at_data_start[i]=True``（通过 start==0 且从未出现 not-above 判断）。
    """
    size = above.size
    start = np.zeros(size, dtype=int)
    started_at_data = np.zeros(size, dtype=bool)
    last_break = -1  # 最后一根 not-above 的位置
    current = -1
    for i in range(size):
        if above[i]:
            if current < 0:
                current = i
                started_at_data[i] = last_break < 0
                start[i] = current
            else:
                start[i] = current
                started_at_data[i] = start[i] == 0 and last_break < 0
        else:
            current = -1
            last_break = i
    return start, above & (start <= np.arange(size))


def _last_not_true(above: np.ndarray) -> np.ndarray:
    """每根之前（含当根）最后一次 not above 的位置；没有则为 -1。"""
    out = np.full(above.size, -1, dtype=int)
    last = -1
    for i, hit in enumerate(above):
        if not hit:
            last = i
        out[i] = last
    return out


def _continuous_since(above: np.ndarray, last_opposite: np.ndarray, first_valid: int) -> np.ndarray:
    """EVERY(above, BARSLAST(opposite)) 的整窗语义。

    - 有严格低于事件：从该事件之后到当根，不能出现任何 not-above（含相等/均线未形成）；
    - 无严格低于事件：从首个有效根起，不能出现 not-above。
    """
    last_break = _last_not_true(above)
    anchor = np.where(last_opposite >= 0, last_opposite, first_valid - 1)
    return above & (last_break <= anchor)


def _last_strict_below(rel_lt: np.ndarray) -> np.ndarray:
    """每根之前（含当根）最后一次严格 below 的位置；没有则为 -1。"""
    out = np.full(rel_lt.size, -1, dtype=int)
    last = -1
    for i, hit in enumerate(rel_lt):
        if hit:
            last = i
        out[i] = last
    return out


def _first_finite(*arrays: np.ndarray) -> int:
    valid = np.ones(arrays[0].size, dtype=bool)
    for arr in arrays:
        valid &= np.isfinite(arr)
    positions = np.flatnonzero(valid)
    return int(positions[0]) if positions.size else int(arrays[0].size)


# ---------------------------------------------------------------------------
# 档位计算
# ---------------------------------------------------------------------------
def _level_series(close: np.ndarray, base: int, N: float, cfg: AlignmentConfig, direction_name: str) -> Dict[str, np.ndarray]:
    f, m, s = lines_by_base(close, int(base), N=N)  # MA1 / MA2 / MA4
    if direction_name == "bull":
        fast_above_slow = gt(f, s, cfg.rel_eps)
        mid_above_slow = gt(m, s, cfg.rel_eps)
        mid_strict_below = lt(m, s, cfg.rel_eps)
        slow_ok = ge(s, s, cfg.rel_eps)  # 占位，稍后替换为参考比较
        first_start, _ = episode_start(fast_above_slow)
        second_start, _ = episode_start(mid_above_slow)
        first_valid = _first_finite(f, m, s)
        last_below = _last_strict_below(mid_strict_below)
        last_fast_below = _last_strict_below(lt(f, s, cfg.rel_eps))
        # EVERY 的整窗语义：最后一次严格低于之后，任何相等/均线未形成都打断。
        continuous_fast = _continuous_since(fast_above_slow, last_fast_below, first_valid)
        continuous_mid = _continuous_since(mid_above_slow, last_below, first_valid)
        slow_ref = np.full(close.size, np.nan)
        valid_ref = last_below >= 0
        slow_ref[valid_ref] = s[last_below[valid_ref]]
        slow_ok = np.zeros(close.size, dtype=bool)
        slow_ok[valid_ref] = ge(s[valid_ref], slow_ref[valid_ref], cfg.rel_eps)
        # 无事件时按项目定义：以首个慢线有效根为锚，慢线不得低于该锚。
        no_ref = ~valid_ref
        if first_valid < close.size:
            slow_ref[no_ref] = s[first_valid]
            slow_ok[no_ref] = np.isfinite(s[no_ref]) & ge(
                s[no_ref], np.full(int(no_ref.sum()), s[first_valid]), cfg.rel_eps
            )
        else:
            slow_ok[no_ref] = False
        active = fast_above_slow & mid_above_slow & continuous_fast & continuous_mid & slow_ok
        return {
            "active": active,
            "continuous_fast": continuous_fast,
            "continuous_mid": continuous_mid,
            "slow_ok": slow_ok,
            "slow_ref": slow_ref,
            "episode_start_fast": first_start,
            "episode_start_mid": second_start,
            "mid_last_below": last_below,
            "fast": f, "mid": m, "slow": s,
        }

    # bear = 多头在价格镜像下的严格镜像
    fast_below_slow = lt(f, s, cfg.rel_eps)
    mid_below_slow = lt(m, s, cfg.rel_eps)
    mid_strict_above = gt(m, s, cfg.rel_eps)
    first_start, _ = episode_start(fast_below_slow)
    second_start, _ = episode_start(mid_below_slow)
    first_valid = _first_finite(f, m, s)
    last_above = _last_strict_below(mid_strict_above)
    last_fast_above = _last_strict_below(gt(f, s, cfg.rel_eps))
    continuous_fast = _continuous_since(fast_below_slow, last_fast_above, first_valid)
    continuous_mid = _continuous_since(mid_below_slow, last_above, first_valid)
    slow_ref = np.full(close.size, np.nan)
    valid_ref = last_above >= 0
    slow_ref[valid_ref] = s[last_above[valid_ref]]
    slow_ok = np.zeros(close.size, dtype=bool)
    slow_ok[valid_ref] = le(s[valid_ref], slow_ref[valid_ref], cfg.rel_eps)
    # 空头镜像：无事件时以首个慢线有效根为锚，慢线不得高于该锚。
    no_ref = ~valid_ref
    if first_valid < close.size:
        slow_ref[no_ref] = s[first_valid]
        slow_ok[no_ref] = np.isfinite(s[no_ref]) & le(
            s[no_ref], np.full(int(no_ref.sum()), s[first_valid]), cfg.rel_eps
        )
    else:
        slow_ok[no_ref] = False
    active = fast_below_slow & mid_below_slow & continuous_fast & continuous_mid & slow_ok
    return {
        "active": active,
        "continuous_fast": continuous_fast,
        "continuous_mid": continuous_mid,
        "slow_ok": slow_ok,
        "slow_ref": slow_ref,
        "episode_start_fast": first_start,
        "episode_start_mid": second_start,
        "mid_last_below": last_above,
        "fast": f, "mid": m, "slow": s,
    }


def _level_name(base: int, direction_name: str) -> str:
    return f"JX_{base}N" if direction_name == "bull" else f"JXK_{base}N"


def series(close: Iterable[float], N: float = 1.0, *, config: Optional[AlignmentConfig] = None) -> Dict[str, Dict[str, np.ndarray]]:
    """逐根计算所有配置档位的多头/空头条件。"""
    cfg = config or DEFAULT_CONFIG
    arr = np.asarray(list(close), dtype=float)
    out: Dict[str, Dict[str, np.ndarray]] = {}
    for direction_name in cfg.directions:
        for base in cfg.bases:
            item = _level_series(arr, int(base), float(N), cfg, direction_name)
            out[_level_name(int(base), direction_name)] = {
                **item,
                "base": int(base),
                "direction": direction_name,
            }
    return out


def _warmup(config: AlignmentConfig, N: float) -> Dict[str, int]:
    return {str(base): int(math.ceil(4 * base * N)) for base in config.bases}


def analyze(
    df: pd.DataFrame,
    N: float = 1.0,
    *,
    config: Optional[AlignmentConfig] = None,
) -> Dict[str, Any]:
    """最后一根读数 + 最近事件 + 状态/质量标记。"""
    cfg = config or DEFAULT_CONFIG
    close = np.asarray(df["close"].to_numpy(dtype=float))
    if close.size == 0:
        raise ValueError("行情为空")
    all_series = series(close, N=N, config=cfg)
    i = close.size - 1
    warmup = _warmup(cfg, N)
    dates = [str(x) for x in df.index]
    levels: Dict[str, Any] = {}
    active: List[str] = []
    for name, item in all_series.items():
        base = int(item["base"])
        direction_name = item["direction"]
        insufficient = close.size < warmup.get(str(base), 4 * base) + 2
        hit = bool(item["active"][i]) and not insufficient
        events: List[Dict[str, Any]] = []
        if cfg.max_events > 0 and hit:
            positions = np.flatnonzero(item["active"])
            for pos in positions[-cfg.max_events:]:
                events.append(
                    {
                        "bar": int(pos),
                        "date": dates[pos] if pos < len(dates) else str(pos),
                        "episode_start_fast": int(item["episode_start_fast"][pos]),
                        "episode_start_mid": int(item["episode_start_mid"][pos]),
                    }
                )
        if insufficient:
            status = "insufficient"
        elif hit:
            status = "ok"
        elif item["mid_last_below"][i] < 0:
            status = "no_cross"
        else:
            status = "no_signal"
        levels[name] = {
            "base": base,
            "direction": direction_name,
            "active": hit,
            "status": status,
            "ma1": _finite(item["fast"][i]),
            "ma2": _finite(item["mid"][i]),
            "ma4": _finite(item["slow"][i]),
            "continuous_fast": bool(item["continuous_fast"][i]),
            "continuous_mid": bool(item["continuous_mid"][i]),
            "slow_ok": bool(item["slow_ok"][i]),
            "slow_ref": _finite(item["slow_ref"][i]),
            "episode_start_fast": int(item["episode_start_fast"][i]) if item["active"][i] or item["continuous_fast"][i] else None,
            "episode_start_mid": int(item["episode_start_mid"][i]) if item["active"][i] or item["continuous_mid"][i] else None,
            "mid_last_below": int(item["mid_last_below"][i]) if item["mid_last_below"][i] >= 0 else None,
            "events": events,
        }
        if hit:
            active.append(name)
    return {
        "directions": list(cfg.directions),
        "levels": levels,
        "active": active,
        "any": bool(active),
        "active_count": len(active),
        "warmup_bars": warmup,
        "config": {
            "bases": list(cfg.bases),
            "directions": list(cfg.directions),
            "rel_eps": cfg.rel_eps,
            "fingerprint": cfg.fingerprint(),
        },
        "assumptions": [
            "MA1=MA(C,B)，MA2=MA(C,2B)，MA4=MA(C,4B)（与基础定义同一均线口径）",
            "EVERY(MA1>MA4, BARSLAST(MA1<MA4)) 用整窗状态实现；最后一次严格低于后，相等/均线未形成都会打断持续条件",
            "第三项在“中线最后一次严格位于慢线下方”的那根取慢线参考值；从未出现该事件时以首个慢线有效根为锚，不误杀数据起点即在多头区间的标的",
            "比较带相对容差 rel_eps（默认 1e-12），可配置",
            "空头为价格镜像扩展；多头为参考公式原义",
        ],
    }


def _finite(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


__all__ = [
    "DEFAULT_BASES",
    "DEFAULT_TOLERANCE",
    "AlignmentConfig",
    "DEFAULT_CONFIG",
    "gt",
    "lt",
    "ge",
    "le",
    "episode_start",
    "series",
    "analyze",
]
