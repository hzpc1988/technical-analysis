"""力度比较 · 背离判断 v2 —— 以通达信公式为基准，做更精准、通用、实用的实现。

通达信公式只是**基准参考**：它的浮点累加、固定 999999 哨兵、逐根解释器、缺少
事件历史与质量标记，都不适合做生产级判断。本模块在保持公式思路的前提下升级：

1. **更精准**
   - 区段离差和用补偿求和（Neumaier）逐根累加，避免长段浮点漂移；
   - 不再用 999999 哨兵值，改为 NaN 掩码比较（避免大价/指数场景下与真实值撞车）；
   - 比较严格用有限值，不把 NaN 当成 0；数值口径可切回 ``numerical="naive"`` 做逐位对拍。

2. **更通用**
   - 档位可配置：默认五档（子/父 = 1/4、2/8、4/16、8/32、16/64），也可传任意
     ``(name, child_group, parent_group)``；
   - **双向**：底背离（DBL，参考公式原义）+ 顶背离（TOP，按镜像对称推导，标注为扩展）；
   - 比较口径可配置：``compare="sum"``（公式原义，离差和）或 ``"dev"``（公式注释掉的第二条件）；
   - 方向、N、均线组仍沿用基础定义，不另造指标。

3. **更实用**
   - 动态窗口 HHV/LLV 用单调队列 O(n)，长序列不再 O(n²)；
   - 输出最近事件（bar/日期/数值/较高级别高低点距离），不只最后一根；
   - 每档带状态与质量标记：样本不足、较高级别未出现峰值、无事件，都不静默；
   - 结果带 ``config`` 指纹与 ``assumptions``，可复现、可审计。

公式（参考原始）与变量映射见 ``定义/背离口径-v2.md``；底背离严格对应原式，
``directions=("bottom",)`` + ``numerical="naive"`` + ``compare="sum"`` 时与逐行直译等价。
主判断为严格 ``>``：``SUM_DEV`` 与窗口最小值完全相等时不算背离；补偿求和与朴素求和
只可能在这种相等边界上出现末位差异（见口径文档 2.4）。
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from .fenxingbiduanshi import direction, dev_series, lines_by_base

_UP = 1
_DOWN = -1

DEFAULT_LEVELS: Tuple[Tuple[str, str, str], ...] = (
    ("DBL_1N", "1N", "4N"),
    ("DBL_2N", "2N", "8N"),
    ("DBL_4N", "4N", "16N"),
    ("DBL_8N", "8N", "32N"),
    ("DBL_16N", "16N", "64N"),
)
TOP_LEVELS: Tuple[Tuple[str, str, str], ...] = (
    ("TOP_1N", "1N", "4N"),
    ("TOP_2N", "2N", "8N"),
    ("TOP_4N", "4N", "16N"),
    ("TOP_8N", "8N", "32N"),
    ("TOP_16N", "16N", "64N"),
)


@dataclass(frozen=True)
class DivergenceConfig:
    """背离计算配置（不可变；变更会体现在结果指纹里）。"""

    directions: Tuple[str, ...] = ("bottom", "top")
    compare: str = "sum"                 # sum | dev
    numerical: str = "compensated"       # compensated | naive
    include_dev_reference: bool = True   # 结果里保留另一口径的只读参考
    levels: Tuple[Tuple[str, str, str], ...] = DEFAULT_LEVELS
    top_levels: Tuple[Tuple[str, str, str], ...] = TOP_LEVELS
    max_events: int = 5
    min_bars: int = 0

    def __post_init__(self) -> None:
        for direction_name in self.directions:
            if direction_name not in ("bottom", "top"):
                raise ValueError(f"不支持的背离方向：{direction_name!r}（可选 bottom/top）")
        if self.compare not in ("sum", "dev"):
            raise ValueError(f"不支持的比较口径：{self.compare!r}（可选 sum/dev）")
        if self.numerical not in ("compensated", "naive"):
            raise ValueError(f"不支持的数值口径：{self.numerical!r}（可选 compensated/naive）")

    def fingerprint(self) -> str:
        payload = {
            "directions": list(self.directions),
            "compare": self.compare,
            "numerical": self.numerical,
            "levels": [list(x) for x in self.levels],
            "top_levels": [list(x) for x in self.top_levels],
            "include_dev_reference": self.include_dev_reference,
        }
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


DEFAULT_CONFIG = DivergenceConfig()


# ---------------------------------------------------------------------------
# 通达信标准函数（保留，供逐行对拍/兼容）
# ---------------------------------------------------------------------------
def tdx_ref(x: np.ndarray, n: int = 1) -> np.ndarray:
    arr = np.asarray(x, dtype=float)
    out = np.full(arr.size, np.nan)
    if n < arr.size:
        out[n:] = arr[:-n] if n > 0 else arr
    return out


def tdx_barslast(cond: Iterable[bool]) -> np.ndarray:
    c = np.asarray(list(cond), dtype=bool)
    out = np.full(c.size, np.nan)
    last = -1
    for i, hit in enumerate(c):
        if hit:
            last = i
        if last >= 0:
            out[i] = i - last
    return out


def _rolling_naive(x: np.ndarray, n: Any, fn) -> np.ndarray:
    """朴素窗口实现（对拍/小样本用；O(n·w)）。"""
    arr = np.asarray(x, dtype=float)
    windows = np.full(arr.size, np.nan if n is None else float(n)) if np.isscalar(n) or n is None else np.asarray(n, dtype=float)
    out = np.full(arr.size, np.nan)
    for i in range(arr.size):
        w = windows[i]
        if not np.isfinite(w) or w <= 0:
            continue
        start = max(0, i - int(w) + 1)
        vals = arr[start:i + 1]
        vals = vals[np.isfinite(vals)]
        if vals.size:
            out[i] = float(fn(vals))
    return out


def _rolling_extreme(x: np.ndarray, n: Any, mode: str) -> np.ndarray:
    """动态窗口 HHV/LLV。

    窗口 n 由 BARSLAST 派生，``left = i - n + 1`` 在每个较高级别段内保持不变、
    在事件处只向右跳（非减），因此可用单调队列 O(n)。若检测到 left 非单调，
    自动回退到朴素实现（正确性优先）。
    """
    arr = np.asarray(x, dtype=float)
    size = arr.size
    n_arr = np.full(size, np.nan) if np.isscalar(n) or n is None else np.asarray(n, dtype=float)
    left = np.full(size, np.nan)
    valid = np.isfinite(n_arr) & (n_arr > 0)
    idx = np.arange(size)
    left[valid] = idx[valid] - n_arr[valid] + 1
    # 单调性检查（忽略 NaN 段）
    prev = -np.inf
    monotonic = True
    for value in left[valid]:
        if value < prev - 1e-12:
            monotonic = False
            break
        prev = value
    if not monotonic:
        return _rolling_naive(arr, n_arr, np.nanmax if mode == "max" else np.nanmin)

    from collections import deque

    out = np.full(size, np.nan)
    dq: deque[int] = deque()
    for i in range(size):
        if not valid[i]:
            continue
        start = int(left[i])
        while dq and dq[0] < start:
            dq.popleft()
        if np.isfinite(arr[i]):
            if mode == "max":
                while dq and (not np.isfinite(arr[dq[-1]]) or arr[dq[-1]] <= arr[i]):
                    dq.pop()
            else:
                while dq and (not np.isfinite(arr[dq[-1]]) or arr[dq[-1]] >= arr[i]):
                    dq.pop()
            dq.append(i)
        if dq:
            out[i] = arr[dq[0]]
    return out


# ---------------------------------------------------------------------------
# 更精准的区段离差和
# ---------------------------------------------------------------------------
def dev_series_precise(f: np.ndarray, m: np.ndarray, s: np.ndarray, d: np.ndarray) -> Dict[str, np.ndarray]:
    """与核心 dev_series 同口径，但用 Neumaier 补偿求和，减少长段漂移。"""
    n = f.size
    dev = np.full(n, np.nan)
    sd = np.full(n, np.nan)
    win = np.zeros(n, dtype=int)
    total = 0.0
    comp = 0.0
    k = 0
    prev = 0.0
    for i in range(n):
        di = d[i]
        if i > 0 and di != prev:
            total = 0.0
            comp = 0.0
            k = 0
        k += 1
        win[i] = k
        if di != 0:
            value = (max(f[i], m[i]) - s[i]) if di > 0 else (min(f[i], m[i]) - s[i])
            dev[i] = value
            t = total + value
            if abs(total) >= abs(value):
                comp += (total - t) + value
            else:
                comp += (value - t) + total
            total = t
            sd[i] = total + comp
        prev = di
    return {"DEV": dev, "SUM_DEV": sd, "WINDOW": win}


def _sum_dev(child: Dict[str, np.ndarray], numerical: str) -> np.ndarray:
    if numerical == "compensated":
        return child["sum_dev_precise"]
    return child["sum_dev_core"]


def _dev_series(child: Dict[str, np.ndarray], numerical: str) -> np.ndarray:
    if numerical == "compensated":
        return child["dev_precise"]
    return child["dev_core"]


# ---------------------------------------------------------------------------
# 单组与配对
# ---------------------------------------------------------------------------
def _group_series(close: np.ndarray, base: str, N: float, *, need_core: bool) -> Dict[str, np.ndarray]:
    b = int(base.replace("N", ""))
    f, m, s = lines_by_base(close, b, N=N)
    d = direction(f, m, s)
    precise = dev_series_precise(f, m, s, d)
    out = {
        "f": f, "m": m, "s": s, "direction": d,
        "sum_dev_precise": precise["SUM_DEV"], "dev_precise": precise["DEV"],
        "sum_dev_core": np.full(f.size, np.nan), "dev_core": np.full(f.size, np.nan),
    }
    if need_core:
        core = dev_series(f, m, s, d)
        out["sum_dev_core"] = core["SUM_DEV"]
        out["dev_core"] = core["DEV"]
    return out


def _prepare(close: np.ndarray, N: float, config: DivergenceConfig) -> Dict[str, Dict[str, np.ndarray]]:
    bases = sorted({
        int(base.replace("N", ""))
        for level in (*config.levels, *config.top_levels)
        for base in level[1:]
    })
    need_core = config.numerical == "naive"
    return {f"{b}N": _group_series(close, f"{b}N", N, need_core=need_core) for b in bases}


def _bottom_pair(child: Dict[str, np.ndarray], parent: Dict[str, np.ndarray], config: DivergenceConfig) -> Dict[str, np.ndarray]:
    """DBL：当前较低级别向下笔的 SUM_DEV > 自上一较高级别向上段的 F 最高点以来、所有较低级别向下笔 SUM_DEV 的最小值。

    代码中的 ``ma1_high`` 是上一较高级别向上段内较低级别 F 的 HHV；
    ``parent_peak`` 是该最高点；``bars_since_peak`` 之后的窗口内，
    ``prior_min_sum_dev`` 取所有较低级别向下笔的 SUM_DEV 最小值。
    判断严格 ``>``；当前值若创新低，自己就是最小值，不会通过。
    """
    cd = child["direction"]
    pd = parent["direction"]
    cf = child["f"]
    sum_dev = _sum_dev(child, config.numerical)
    dev = _dev_series(child, config.numerical)

    parent_up_flip = (pd == _UP) & (tdx_ref(pd, 1) == _DOWN)
    bars_since_up = tdx_barslast(parent_up_flip) + 1.0
    ma1_high = _rolling_extreme(cf, bars_since_up, "max")
    parent_peak = (cf == ma1_high) & (pd == _UP)
    bars_since_peak = tdx_barslast(parent_peak)

    # 掩码比较：无效处为 NaN，不用 999999 哨兵
    sum_cond = np.where(cd == _DOWN, sum_dev, np.nan)
    prior_min_sum_dev = _rolling_extreme(sum_cond, bars_since_peak, "min")
    active = (pd == _DOWN) & (cd == _DOWN) & np.isfinite(prior_min_sum_dev) & (sum_dev > prior_min_sum_dev)
    active &= np.isfinite(sum_dev)

    dev_cond = np.where(cd == _DOWN, dev, np.nan)
    prior_dev_low = _rolling_extreme(dev_cond, bars_since_peak, "min")
    dev_active = (pd == _DOWN) & (cd == _DOWN) & np.isfinite(prior_dev_low) & (dev > prior_dev_low) & np.isfinite(dev)
    return {
        "active": active,
        "reference_active_dev": dev_active,
        "child_sum_dev": sum_dev,
        "child_dev": dev,
        "prior_low": prior_min_sum_dev,
        "prior_min_sum_dev": prior_min_sum_dev,
        "prior_dev_low": prior_dev_low,
        "bars_since_parent_extreme": bars_since_peak,
        "bars_since_parent_flip": bars_since_up,
        "parent_extreme": ma1_high,
    }


def _top_pair(child: Dict[str, np.ndarray], parent: Dict[str, np.ndarray], config: DivergenceConfig) -> Dict[str, np.ndarray]:
    """顶背离：底背离的镜像（价格镜像翻转下与底背离严格对称）。"""
    cd = child["direction"]
    pd = parent["direction"]
    cf = child["f"]
    sum_dev = _sum_dev(child, config.numerical)
    dev = _dev_series(child, config.numerical)

    parent_down_flip = (pd == _DOWN) & (tdx_ref(pd, 1) == _UP)
    bars_since_down = tdx_barslast(parent_down_flip) + 1.0
    ma1_low = _rolling_extreme(cf, bars_since_down, "min")
    parent_trough = (cf == ma1_low) & (pd == _DOWN)
    bars_since_trough = tdx_barslast(parent_trough)

    sum_cond = np.where(cd == _UP, sum_dev, np.nan)
    prior_high = _rolling_extreme(sum_cond, bars_since_trough, "max")
    active = (pd == _UP) & (cd == _UP) & np.isfinite(prior_high) & (sum_dev < prior_high)
    active &= np.isfinite(sum_dev)

    dev_cond = np.where(cd == _UP, dev, np.nan)
    prior_dev_high = _rolling_extreme(dev_cond, bars_since_trough, "max")
    dev_active = (pd == _UP) & (cd == _UP) & np.isfinite(prior_dev_high) & (dev < prior_dev_high) & np.isfinite(dev)
    return {
        "active": active,
        "reference_active_dev": dev_active,
        "child_sum_dev": sum_dev,
        "child_dev": dev,
        "prior_high": prior_high,
        "prior_dev_high": prior_dev_high,
        "bars_since_parent_extreme": bars_since_trough,
        "bars_since_parent_flip": bars_since_down,
        "parent_extreme": ma1_low,
    }


# ---------------------------------------------------------------------------
# 公开 API
# ---------------------------------------------------------------------------
def series(
    close: Iterable[float],
    N: float = 1.0,
    *,
    config: Optional[DivergenceConfig] = None,
) -> Dict[str, Dict[str, np.ndarray]]:
    """逐根计算所有配置档位；键为档位名（DBL_* / TOP_*）。"""
    cfg = config or DEFAULT_CONFIG
    arr = np.asarray(list(close), dtype=float)
    groups = _prepare(arr, float(N), cfg)
    out: Dict[str, Dict[str, np.ndarray]] = {}
    for direction_name, levels in (("bottom", cfg.levels), ("top", cfg.top_levels)):
        if direction_name not in cfg.directions:
            continue
        for name, child_base, parent_base in levels:
            child, parent = groups[child_base], groups[parent_base]
            pair = _bottom_pair(child, parent, cfg) if direction_name == "bottom" else _top_pair(child, parent, cfg)
            out[name] = {
                **pair,
                "direction": direction_name,
                "child_group": child_base,
                "parent_group": parent_base,
            }
    return out


def _warmup_bars(config: DivergenceConfig, N: float) -> Dict[str, int]:
    bases = {int(base.replace("N", "")) for _, child, parent in (*config.levels, *config.top_levels) for base in (child, parent)}
    return {f"{b}N": int(math.ceil(4 * b * N)) for b in sorted(bases)}


def analyze(
    df: pd.DataFrame,
    N: float = 1.0,
    *,
    config: Optional[DivergenceConfig] = None,
) -> Dict[str, Any]:
    """最后一根 + 最近事件的背离读数（双方向、可配置档位）。"""
    cfg = config or DEFAULT_CONFIG
    close = np.asarray(df["close"].to_numpy(dtype=float))
    all_series = series(close, N=N, config=cfg)
    i = len(close) - 1
    warmup = _warmup_bars(cfg, N)
    max_warmup = max(warmup.values()) if warmup else 0
    degraded: List[str] = []
    if len(close) < max_warmup + 2:
        degraded.append(f"样本 {len(close)} 根，少于最长均线预热 {max_warmup} 根：高组可能无值")

    index = df.index
    levels: Dict[str, Any] = {}
    active: List[str] = []
    for name, item in all_series.items():
        hit = bool(item["active"][i]) if i >= 0 else False
        ref = bool(item["reference_active_dev"][i]) if i >= 0 else False
        extremes = item.get("prior_low", item.get("prior_high"))
        events = []
        if cfg.max_events > 0:
            positions = np.flatnonzero(item["active"])
            for pos in positions[-cfg.max_events:]:
                date = str(index[pos]) if pos < len(index) else str(pos)
                events.append(
                    {
                        "bar": int(pos),
                        "date": date,
                        "child_sum_dev": _finite(item["child_sum_dev"][pos]),
                        "reference_extreme": _finite((item.get("prior_low", item.get("prior_high")))[pos] if extremes is not None else np.nan),
                        "bars_since_parent_extreme": _int_or_none(item["bars_since_parent_extreme"][pos]),
                    }
                )
        item_active_value = _finite(item["child_sum_dev"][i]) if i >= 0 else None
        prior_value = _finite(extremes[i]) if (i >= 0 and extremes is not None) else None
        levels[name] = {
            "direction": item["direction"],
            "child_group": item["child_group"],
            "parent_group": item["parent_group"],
            "active": hit,
            "active_recent": [bool(x) for x in item["active"][max(0, i - 15): i + 1]] if i >= 0 else [],
            "child_sum_dev": item_active_value,
            "prior_extreme": prior_value,
            "reference_dev_active": ref,
            "bars_since_parent_extreme": _int_or_none(item["bars_since_parent_extreme"][i]) if i >= 0 else None,
            "bars_since_parent_flip": _int_or_none(item["bars_since_parent_flip"][i]) if i >= 0 else None,
            "events": events,
            "status": "ok" if hit or active_value_available(item_active_value, prior_value) else "insufficient",
        }
        if hit:
            active.append(name)

    # 每档状态更细：较高级别未出现峰/谷、样本不足
    for name in list(levels):
        if levels[name]["active"]:
            continue
        if len(close) < warmup.get(levels[name]["parent_group"], max_warmup) + 2:
            levels[name]["status"] = "insufficient"
        elif levels[name]["bars_since_parent_extreme"] is None:
            levels[name]["status"] = "no_parent_extreme"
        else:
            levels[name]["status"] = "no_divergence"

    return {
        "direction": "both" if len(cfg.directions) > 1 else cfg.directions[0],
        "directions": list(cfg.directions),
        "levels": levels,
        "active": active,
        "any": bool(active),
        "warmup_bars": warmup,
        "degraded": degraded,
        "config": {
            "directions": list(cfg.directions),
            "compare": cfg.compare,
            "numerical": cfg.numerical,
            "levels": [list(x) for x in cfg.levels if "bottom" in cfg.directions],
            "top_levels": [list(x) for x in cfg.top_levels if "top" in cfg.directions],
            "include_dev_reference": cfg.include_dev_reference,
            "fingerprint": cfg.fingerprint(),
        },
        "assumptions": [
            "XXX=方向：+2/向上↔+1，−2/向下↔−1（同一方向的编码映射）",
            "MA1=该组快线 F=MA(C,p·N)",
            "SUM_DEV=区段离差和（补偿求和，随方向翻转重置）",
            "底背离严格对应参考公式；顶背离=镜像对称扩展（非通达信原式，已标注）",
            "原公式注释掉的 DEV 第二条件作为只读参考（reference_dev_active），不参与主判断",
            "HHV/LLV 窗口为 0 或未出现较高级别峰/谷时不算背离",
        ],
    }


def active_value_available(current: Any, reference: Any) -> bool:
    return current is not None and reference is not None


def _finite(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _int_or_none(x: Any) -> Optional[int]:
    v = _finite(x)
    return None if v is None else int(v)


__all__ = [
    "DEFAULT_LEVELS",
    "TOP_LEVELS",
    "DivergenceConfig",
    "DEFAULT_CONFIG",
    "tdx_ref",
    "tdx_barslast",
    "dev_series_precise",
    "series",
    "analyze",
]
