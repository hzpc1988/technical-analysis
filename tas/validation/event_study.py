"""背离事件研究：信号出现后的前向收益分布、胜率、基准对比、样本外分割、多重检验修正。

**定位**：这是“统计有效性验证”，不是买卖建议、不是回测收益宣传。

方法（可复现）：
1. 信号：``tas.engine.divergence.series`` 的 active（第 i 根只用 ≤i 数据）；
2. 前向收益：``close[i+h]/close[i]-1``，h ∈ horizons；t+h 越界的样本剔除；
3. 非重叠采样：同一档位内，选中的事件彼此至少间隔 h 根（避免重叠窗口把 n 虚增）；
4. 基准：同一标的全样本（同样有前向收益的根）的均值/胜率；
5. 统计：均值、中位数、标准差、胜率、相对基准 lift、单样本 t 检验（正态近似 p）、
   Bonferroni 修正（跨 档位×方向×horizon 的检验数）；
6. 样本外：事件按时间排序，前 70% 为 in-sample、后 30% 为 out-of-sample，分别给统计量。

**必须知道的边界**：
- 正态近似 p 值在 n 小时不精确，只作描述；n < 3 不给 t/p；
- 事件之间可能存在市场状态相关，非独立；Bonferroni 只修正检验次数，不修正相关性；
- 这是历史描述，不保证未来；不构成投资建议。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from ..engine import divergence

DEFAULT_HORIZONS: Tuple[int, ...] = (1, 3, 5, 10, 20)


def forward_return(close: np.ndarray, horizon: int) -> np.ndarray:
    """前向收益 ``close[i+h]/close[i]-1``；越界为 NaN。"""
    arr = np.asarray(close, dtype=float)
    out = np.full(arr.size, np.nan)
    if horizon < 1:
        raise ValueError(f"horizon 必须 >= 1，收到 {horizon}")
    if horizon < arr.size:
        out[:-horizon] = arr[horizon:] / arr[:-horizon] - 1.0
    return out


def _normal_two_sided_p(z: float) -> float:
    """正态近似双尾 p：erfc(|z|/sqrt(2))。"""
    if not math.isfinite(z):
        return float("nan")
    return math.erfc(abs(z) / math.sqrt(2.0))


def _stats(values: np.ndarray) -> Dict[str, Any]:
    vals = np.asarray(values, dtype=float)
    vals = vals[np.isfinite(vals)]
    n = int(vals.size)
    if n == 0:
        return {"n": 0, "mean": None, "median": None, "std": None, "win_rate": None, "t": None, "p": None}
    mean = float(np.mean(vals))
    std = float(np.std(vals, ddof=1)) if n >= 2 else None
    t = None
    p = None
    if std is not None and std > 0 and n >= 3:
        t = mean / (std / math.sqrt(n))
        p = _normal_two_sided_p(float(t))
    return {
        "n": n,
        "mean": mean,
        "median": float(np.median(vals)),
        "std": std,
        "win_rate": float(np.mean(vals > 0)),
        "t": t,
        "p": p,
    }


def _non_overlapping(bars: Sequence[int], horizon: int) -> List[int]:
    selected: List[int] = []
    last = -10**18
    for bar in sorted(int(x) for x in bars):
        if bar - last >= horizon:
            selected.append(bar)
            last = bar
    return selected


def _pick_events(series: Dict[str, Dict[str, np.ndarray]], horizons: Sequence[int]) -> Dict[str, Dict[int, List[int]]]:
    """{档位: {方向: 事件 bar 列表}}。"""
    out: Dict[str, Dict[int, List[int]]] = {}
    for name, item in series.items():
        positions = np.flatnonzero(item["active"])
        direction_value = 1 if item.get("direction") == "bottom" else -1
        out[name] = {"direction": direction_value, "bars": [int(p) for p in positions]}
    return out


def event_study(
    df: pd.DataFrame,
    *,
    horizons: Sequence[int] = DEFAULT_HORIZONS,
    N: float = 1.0,
    config: Optional[divergence.DivergenceConfig] = None,
    in_sample_ratio: float = 0.7,
) -> Dict[str, Any]:
    """对单标的跑背离事件研究；返回可 JSON 化的完整结果。"""
    close = np.asarray(df["close"].to_numpy(dtype=float))
    if close.size == 0:
        raise ValueError("行情为空")
    horizons = tuple(int(h) for h in horizons)
    if not horizons or min(horizons) < 1:
        raise ValueError("horizons 必须为正整数序列")
    series = divergence.series(close, N=N, config=config)
    events = _pick_events(series, horizons)
    fwd = {h: forward_return(close, h) for h in horizons}
    dates = [str(x) for x in df.index]

    levels: Dict[str, Any] = {}
    pooled_by_h: Dict[int, List[float]] = {h: [] for h in horizons}
    tests = 0
    for name, item in events.items():
        direction_value = item["direction"]
        bars_all = item["bars"]
        entry: Dict[str, Any] = {
            "direction": "bottom" if direction_value > 0 else "top",
            "events_total": len(bars_all),
            "returns": {},
        }
        for h in horizons:
            bars = _non_overlapping(bars_all, h)
            values = np.array([fwd[h][b] for b in bars if np.isfinite(fwd[h][b])], dtype=float)
            baseline = fwd[h][np.isfinite(fwd[h])]
            stats = _stats(values)
            base_stats = _stats(baseline)
            lift = None
            if stats["mean"] is not None and base_stats["mean"] is not None:
                lift = stats["mean"] - base_stats["mean"]
            n_tests_before = tests
            tests += 1
            entry["returns"][str(h)] = {
                **stats,
                "events_used": len(bars),
                "baseline_mean": base_stats["mean"],
                "baseline_win_rate": base_stats["win_rate"],
                "lift_vs_baseline": lift,
                "bonferroni_rank": n_tests_before,
            }
            pooled_by_h[h].extend(values.tolist())
        levels[name] = entry

    # 样本外分割（pooled，按事件时间中位切）
    oos = _split_stats(events, fwd, in_sample_ratio)
    pooled = {}
    for h in horizons:
        values = np.array(pooled_by_h[h], dtype=float)
        baseline = fwd[h][np.isfinite(fwd[h])]
        stats = _stats(values)
        base_stats = _stats(baseline)
        pooled[str(h)] = {
            **stats,
            "baseline_mean": base_stats["mean"],
            "baseline_win_rate": base_stats["win_rate"],
            "lift_vs_baseline": (stats["mean"] - base_stats["mean"]) if (stats["mean"] is not None and base_stats["mean"] is not None) else None,
        }

    # Bonferroni：对全部 p 值做修正
    p_values = []
    for level in levels.values():
        for item in level["returns"].values():
            if item.get("p") is not None:
                p_values.append(item["p"])
    bonferroni_alpha = 0.05 / len(p_values) if p_values else None
    for level in levels.values():
        for item in level["returns"].values():
            item["bonferroni_significant"] = (
                bool(item.get("p") is not None and bonferroni_alpha is not None and item["p"] <= bonferroni_alpha)
            )

    return {
        "symbol": str(df.attrs.get("symbol", "")),
        "bars": int(close.size),
        "start": dates[0] if dates else "",
        "end": dates[-1] if dates else "",
        "horizons": list(horizons),
        "config": {
            "N": float(N),
            "in_sample_ratio": float(in_sample_ratio),
            "divergence": (config or divergence.DEFAULT_CONFIG).fingerprint(),
        },
        "events": {name: {"direction": "bottom" if item["direction"] > 0 else "top", "bars": item["bars"]} for name, item in events.items()},
        "levels": levels,
        "pooled": pooled,
        "out_of_sample": oos,
        "multiple_testing": {
            "tests": tests,
            "tests_with_p": len(p_values),
            "bonferroni_alpha": bonferroni_alpha,
            "p_values": p_values,
        },
        "method": {
            "forward_return": "close[i+h]/close[i]-1",
            "non_overlapping": "同一档位内事件至少间隔 h 根",
            "baseline": "同标的全样本（有前向收益的根）",
            "p_value": "单样本 t 检验的正态近似双尾 p；n<3 不给",
            "multiplicity": "Bonferroni 0.05/tests",
            "in_sample_ratio": float(in_sample_ratio),
        },
        "disclaimer": "历史统计描述，不是买卖建议、不保证未来；事件可能相关，Bonferroni 不修正相关性。",
    }


def _split_stats(
    events: Dict[str, Dict[str, Any]],
    fwd: Dict[int, np.ndarray],
    ratio: float,
) -> Dict[str, Any]:
    """按事件时间排序，前 ratio 为样本内、后为样本外（pooled）。"""
    horizon_list = sorted(fwd)
    all_bars: List[int] = []
    for item in events.values():
        all_bars.extend(item["bars"])
    all_bars = sorted(set(all_bars))
    if not all_bars:
        return {"in_sample": {}, "out_of_sample": {}}
    split = all_bars[max(0, min(len(all_bars) - 1, int(len(all_bars) * ratio)))]
    in_bars = [b for b in all_bars if b <= split]
    out_bars = [b for b in all_bars if b > split]
    result = {"split_bar": int(split), "in_sample": {}, "out_of_sample": {}}
    for name, bars in (("in_sample", in_bars), ("out_of_sample", out_bars)):
        for h in horizon_list:
            values = np.array([fwd[h][b] for b in bars if np.isfinite(fwd[h][b])], dtype=float)
            result[name][str(h)] = _stats(values)
    return result


def summarize_event_study(result: Dict[str, Any]) -> str:
    """把事件研究结果转成一段 Markdown（给人看）。"""
    lines = [
        f"# 背离事件研究 · {result.get('symbol') or '—'}",
        f"- 样本：{result.get('bars')} 根，{result.get('start')} ~ {result.get('end')}",
        f"- 方法：前向收益 + 非重叠采样 + 同标的全样本基准；{result.get('disclaimer', '')}",
        "",
        "## 分档统计（相对基准）",
        "| 档位 | 方向 | 事件 | h | n | 均值 | 胜率 | 基准均值 | lift | p | Bonferroni |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for level, item in (result.get("levels") or {}).items():
        for h, stats in (item.get("returns") or {}).items():
            lines.append(
                "| {level} | {direction} | {events} | {h} | {n} | {mean} | {win} | {base} | {lift} | {p} | {sig} |".format(
                    level=level,
                    direction=item.get("direction", ""),
                    events=item.get("events_total", ""),
                    h=h,
                    n=stats.get("n", ""),
                    mean=_fmt(stats.get("mean")),
                    win=_fmt(stats.get("win_rate")),
                    base=_fmt(stats.get("baseline_mean")),
                    lift=_fmt(stats.get("lift_vs_baseline")),
                    p=_fmt(stats.get("p")),
                    sig="是" if stats.get("bonferroni_significant") else "—",
                )
            )
    lines.append("")
    lines.append("## 样本外（pooled）")
    lines.append("| h | 样本内 n | 样本内均值 | 样本外 n | 样本外均值 |")
    lines.append("|---:|---:|---:|---:|---:|")
    oos = result.get("out_of_sample") or {}
    for h in result.get("horizons", []):
        a = (oos.get("in_sample") or {}).get(str(h), {})
        b = (oos.get("out_of_sample") or {}).get(str(h), {})
        lines.append(f"| {h} | {a.get('n', '')} | {_fmt(a.get('mean'))} | {b.get('n', '')} | {_fmt(b.get('mean'))} |")
    lines.append("")
    return "\n".join(lines)


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(number):
        return "—"
    return f"{number:.4f}"
