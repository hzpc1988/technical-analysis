"""力度：段级统计、力度读数与四层力度汇总（v1 基线）。

口径见 `tas/engine/API.md` §4 与 `定义/分型笔段势-均线组-方向-力度.md`：

- 力度是**段级**概念：按 8 类标签（`state_name`，含方向）连续区间切段，
  段与段之间比较「这一段比上一段更猛还是更弱」；
- 归一化用慢线：`power = |mean_dev| / |S(段末)|`；
- 所有阈值从 spec 读取，缺省值与 `spec/strength/default.json` 的 ``params`` 一致，
  允许调用方用部分字典覆盖（也接受整份 spec，即带顶层 ``params`` 的 JSON 结构）。

纯函数：不读文件、不联网、不打印；同一输入多次运行结果完全一致。
"""
from __future__ import annotations

import math
from typing import Dict, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from .fenxingbiduanshi import (
    GROUP_ORDER,
    dev_series,
    direction,
    lines,
    state_name,
)

#: `spec/strength/default.json` 的 ``params``，逐字段一致（改这里必须同步 spec）。
DEFAULT_STRENGTH_SPEC: Dict = {
    "normalization": "slow_line",
    "weak_ratio": 0.8,
    "strong_ratio": 1.2,
    "very_weak_ratio": 0.5,
    "very_strong_ratio": 1.5,
    "flat_eps": 0.02,
    "momentum_eps": 0.02,
    "min_segment_bars": 3,
    "state_labels": ["极强", "强", "中", "弱", "极弱"],
}

#: 与 `spec/strength/default.json` 的 ``spec_version`` 对应的字符串版本。
DEFAULT_SPEC_VERSION = "2"

#: `segment_stats` 的列顺序（契约，下游按名字取，顺序也固定）。
SEGMENT_COLUMNS: Tuple[str, ...] = (
    "level", "direction", "start_pos", "end_pos", "start_date", "end_date",
    "bars", "label", "change_pct", "dev_last", "sum_dev", "mean_dev",
    "mean_dev_rel", "is_current",
)

#: 8 类标签（用于文档与测试；识别仍以 `state_name` 为准）。
_EIGHT_CLASSES: Tuple[str, ...] = (
    "F>M>S·向上", "M>F>S·向上", "S>M>F·向下", "S>F>M·向下",
    "F>S>M·向上", "F>S>M·向下", "M>S>F·向上", "M>S>F·向下",
)


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------
def _as_frame(df) -> pd.DataFrame:
    """兼容 DataFrame 与 BarFrame（契约层对象带 ``frame`` 属性）。"""
    if isinstance(df, pd.DataFrame):
        return df
    frame = getattr(df, "frame", None)
    if isinstance(frame, pd.DataFrame):
        return frame
    raise TypeError(f"需要 pandas.DataFrame 或带 frame 属性的 BarFrame，收到 {type(df).__name__}")


def _close_of(df: pd.DataFrame) -> np.ndarray:
    return np.asarray(df["close"].to_numpy(dtype=float), dtype=float)


def _finite_or_none(x) -> Optional[float]:
    """NaN / inf / 不可转换 → None，其余转 float。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _ratio_safe(cur: Optional[float], prev: Optional[float]) -> Optional[float]:
    """cur / prev；任一侧缺失或分母为 0 → None（不做除零，不返回 inf）。"""
    if cur is None or prev is None or prev == 0:
        return None
    return cur / prev


def _resolve_spec(spec: Optional[Dict]) -> Tuple[Dict, str]:
    """合并 spec 与默认值，返回 (参数, spec_version 字符串)。

    支持三种输入：
    1. ``None``：全用默认；
    2. 整份 spec（含顶层 ``params`` 与可选的 ``spec_version``）；
    3. 部分参数字典（直接覆盖同名参数）。
    """
    if spec is None:
        return dict(DEFAULT_STRENGTH_SPEC), DEFAULT_SPEC_VERSION
    if not isinstance(spec, dict):
        raise TypeError(f"spec 必须是 dict 或 None，收到 {type(spec).__name__}")

    version = DEFAULT_SPEC_VERSION
    if "spec_version" in spec:
        version = str(spec["spec_version"])

    nested = spec.get("params")
    if isinstance(nested, dict):
        raw: Dict = dict(nested)
    else:
        # 部分参数字典：只认已知键，spec_id / spec_version 等元数据不进来。
        raw = dict(spec)

    # 未知键忽略、缺键用默认；已支持的扩展开关只有下面两个。
    allowed = set(DEFAULT_STRENGTH_SPEC) | {"flags_enabled", "enabled_flags"}
    overrides = {k: v for k, v in raw.items() if k in allowed}

    params = dict(DEFAULT_STRENGTH_SPEC)
    params.update(overrides)
    return params, version


def _date_text(index, pos: int) -> str:
    """把 df.index 的某一位置格式化成 YYYY-MM-DD；非日期索引退回 str。"""
    try:
        stamp = pd.Timestamp(index[pos])
    except (TypeError, ValueError):
        return str(index[pos])
    if pd.isna(stamp):
        return ""
    return stamp.strftime("%Y-%m-%d")


def _level_view(df: pd.DataFrame, level: str, N: float = 1.0,
                set_: str = "第1组") -> Dict[str, np.ndarray]:
    """算出某一层的三线、方向、离差、8 类标签与基线口径的力度动量。

    这里逐行复刻 `fenxingbiduanshi.analyze` 里 momentum 的算法，
    保证力度读数里的 momentum 与 `analyze()` 完全同口径（测试守护）。
    """
    if level not in GROUP_ORDER:
        raise ValueError(f"level 必须是 {GROUP_ORDER} 之一，收到 {level!r}")
    close = _close_of(df)
    f, m, s = lines(close, level, N, set_)
    d = direction(f, m, s)
    dv = dev_series(f, m, s, d)

    n = close.size
    labels = np.empty(n, dtype=object)
    for i in range(n):
        labels[i] = state_name(float(f[i]), float(m[i]), float(s[i]), int(d[i]))

    momentum = "—"
    since = 0
    if n:
        i = n - 1
        change = np.where(np.diff(d) != 0)[0]
        since = int(i - change[-1]) if change.size else (i + 1 if d[i] != 0 else 0)
        md = dv["MEAN_DEV"]
        a_now = abs(md[i])
        a_prev = abs(md[i - 1]) if i > 0 else math.nan
        if since > 0 and np.isfinite(a_now) and np.isfinite(a_prev):
            if a_now > a_prev:
                momentum = "增强"
            elif a_now < a_prev:
                momentum = "衰减"
            else:
                momentum = "持平"

    return {
        "close": close, "f": f, "m": m, "s": s, "d": d,
        "dev": dv["DEV"], "sum_dev": dv["SUM_DEV"],
        "mean_dev": dv["MEAN_DEV"], "window": dv["WINDOW"],
        "labels": labels, "momentum": momentum, "since": since,
    }


def _segments_from_view(df: pd.DataFrame, level: str, view: Dict[str, np.ndarray]) -> pd.DataFrame:
    """按 8 类标签连续区间切段，逐段给出契约列。"""
    close = view["close"]
    s = view["s"]
    d = view["d"]
    dev = view["dev"]
    labels = view["labels"]
    n = close.size

    if n == 0:
        return pd.DataFrame(columns=list(SEGMENT_COLUMNS))

    cuts = np.r_[0, np.where(labels[1:] != labels[:-1])[0] + 1, n]
    index = df.index
    rows = []
    last_seg = len(cuts) - 2
    for k, (a, b) in enumerate(zip(cuts[:-1], cuts[1:])):
        a = int(a)
        b = int(b) - 1
        bars = b - a + 1
        seg_dev = dev[a:b + 1]
        finite = np.isfinite(seg_dev)
        # 段内没有任何离差（缺线段）时留 NaN，不假累加成 0。
        sum_dev = float(np.nansum(seg_dev)) if finite.any() else math.nan
        mean_dev = sum_dev / bars if finite.any() else math.nan
        s_end = float(s[b])
        if math.isfinite(s_end) and abs(s_end) >= 1e-12 and math.isfinite(mean_dev):
            mean_dev_rel = abs(mean_dev) / abs(s_end)
        else:
            mean_dev_rel = math.nan
        change_pct = float((close[b] / close[a] - 1.0) * 100.0) if b > a else 0.0
        rows.append({
            "level": level,
            "direction": int(d[b]),
            "start_pos": a,
            "end_pos": b,
            "start_date": _date_text(index, a),
            "end_date": _date_text(index, b),
            "bars": bars,
            "label": str(labels[a]),
            "change_pct": change_pct,
            "dev_last": float(dev[b]),
            "sum_dev": sum_dev,
            "mean_dev": mean_dev,
            "mean_dev_rel": mean_dev_rel,
            "is_current": bool(k == last_seg),
        })
    return pd.DataFrame(rows, columns=list(SEGMENT_COLUMNS))


# ---------------------------------------------------------------------------
# 4.1 段统计
# ---------------------------------------------------------------------------
def segment_stats(df, level: str, N: float = 1.0, set_: str = "第1组") -> pd.DataFrame:
    """某一层按 8 类标签切段后的逐段统计。

    列定义见 `tas/engine/API.md` §4.1。`df` 需含 ``close`` 列与日期索引
    （也接受带 ``frame`` 的 BarFrame）。
    """
    frame = _as_frame(df)
    view = _level_view(frame, level, N, set_)
    return _segments_from_view(frame, level, view)


# ---------------------------------------------------------------------------
# 4.2 力度读数
# ---------------------------------------------------------------------------
def _null_reading(level: str, spec_version: str, segments: int = 0,
                  momentum: str = "—", flags: Optional[Sequence[str]] = None) -> Dict:
    """无方向 / 段不存在时的降级读数：数值全 None，不抛异常。"""
    head = ["无方向"] if flags is None else list(flags)
    return {
        "level": level,
        "direction": 0,
        "power": None,
        "power_prev_same": None,
        "ratio_prev_same": None,
        "power_prev_opposite": None,
        "ratio_prev_opposite": None,
        "momentum": momentum,
        "state": "—",
        "flags": head,
        "spec_version": spec_version,
        "segments": int(segments),
    }


def _state_of(ratio: Optional[float], params: Dict) -> str:
    """§4.3 力度状态分档；ratio 为 None 时返回「—」。"""
    labels = params.get("state_labels")
    if not isinstance(labels, (list, tuple)) or len(labels) < 5:
        labels = DEFAULT_STRENGTH_SPEC["state_labels"]
    if ratio is None:
        return "—"
    if ratio >= params["very_strong_ratio"]:
        return str(labels[0])
    if ratio >= params["strong_ratio"]:
        return str(labels[1])
    if ratio >= params["weak_ratio"]:
        return str(labels[2])
    if ratio >= params["very_weak_ratio"]:
        return str(labels[3])
    return str(labels[4])


def _build_flags(momentum: str, ratio_same: Optional[float],
                 ratio_opposite: Optional[float], bars: int, params: Dict) -> list:
    """§4.4 flags。各条独立判断，spec 可覆盖阈值、可整体/按条目关闭。"""
    enabled = params.get("enabled_flags")
    if enabled is None:
        allow = None
    else:
        allow = {str(x) for x in enabled}
    if params.get("flags_enabled") is False:
        allow = set()

    flags = []

    def add(name: str) -> None:
        if allow is None or name in allow:
            flags.append(name)

    if momentum == "增强":
        add("力度增强")
    if momentum == "衰减":
        add("力度衰减")
    if ratio_same is not None and ratio_same < params["weak_ratio"] and momentum == "衰减":
        add("同向力度衰减")
    if ratio_opposite is not None and ratio_opposite > params["strong_ratio"]:
        add("反向力度占优")
    if bars < params["min_segment_bars"]:
        add("段偏短")
    return flags


def strength_last(df, level: str, N: float = 1.0, set_: str = "第1组",
                  spec: Optional[Dict] = None) -> Dict:
    """某一层**当前段**的力度读数（契约见 API §4.2）。

    - `power` = 当前段 |mean_dev_rel|；
    - `power_prev_same` / `power_prev_opposite` 取最近一个同向 / 反向段；
    - `ratio_*` 为当前 power 除以前述 power，无前段或分母为 0 → None；
    - 无方向或段不存在时各数值为 None、state=「—」、flags 含「无方向」，不抛异常。
    """
    params, version = _resolve_spec(spec)
    frame = _as_frame(df)
    view = _level_view(frame, level, N, set_)
    stats = _segments_from_view(frame, level, view)

    if stats.empty:
        return _null_reading(level, version, segments=0, momentum=view["momentum"])

    last = stats.iloc[-1]
    direction_now = int(last["direction"])
    if direction_now == 0:
        return _null_reading(level, version, segments=len(stats),
                             momentum=view["momentum"])

    power = _finite_or_none(last["mean_dev_rel"])

    def _prev_power(want: int) -> Optional[float]:
        prior = stats.iloc[:-1]
        prior = prior[prior["direction"] == want]
        if prior.empty:
            return None
        return _finite_or_none(prior.iloc[-1]["mean_dev_rel"])

    power_prev_same = _prev_power(direction_now)
    power_prev_opposite = _prev_power(-direction_now)

    def _ratio(cur: Optional[float], prev: Optional[float]) -> Optional[float]:
        return _ratio_safe(cur, prev)

    ratio_same = _ratio(power, power_prev_same)
    ratio_opposite = _ratio(power, power_prev_opposite)
    momentum = str(view["momentum"])

    return {
        "level": level,
        "direction": direction_now,
        "power": power,
        "power_prev_same": power_prev_same,
        "ratio_prev_same": ratio_same,
        "power_prev_opposite": power_prev_opposite,
        "ratio_prev_opposite": ratio_opposite,
        "momentum": momentum,
        "state": _state_of(ratio_same, params),
        "flags": _build_flags(momentum, ratio_same, ratio_opposite,
                              int(last["bars"]), params),
        "spec_version": version,
        "segments": int(len(stats)),
    }


def strength_profile(df, N: float = 1.0, set_: str = "第1组",
                     spec: Optional[Dict] = None) -> Dict:
    """四层力度汇总（契约见 API §4.2）。

    - `levels`：分型/笔/段/势 各自的 `strength_last`；
    - `resonance`：四层方向全等且非 0 → 「四项同向」；任一为 0 → 「含无方向」；否则「分歧」；
    - `resonance_dir`：四项同向时的方向，否则 0；
    - `alignment.with_势`：与「势」同向的层级数（0–4，含蓄势自身；势无方向时记 0）。
    """
    params, version = _resolve_spec(spec)
    frame = _as_frame(df)
    levels = {g: strength_last(frame, g, N, set_, spec) for g in GROUP_ORDER}

    dirs = {g: int(levels[g]["direction"]) for g in GROUP_ORDER}
    notes = []
    if 0 in dirs.values():
        resonance = "含无方向"
        resonance_dir = 0
    elif len(set(dirs.values())) == 1:
        resonance = "四项同向"
        resonance_dir = dirs["势"]
    else:
        resonance = "分歧"
        resonance_dir = 0

    for g in GROUP_ORDER:
        if dirs[g] == 0:
            notes.append(f"{g}方向未定")

    shi_dir = dirs["势"]
    if shi_dir == 0:
        alignment = 0
        notes.append("势无方向，alignment 记 0")
    else:
        alignment = sum(1 for g in GROUP_ORDER if dirs[g] == shi_dir)

    return {
        "levels": levels,
        "resonance": resonance,
        "resonance_dir": resonance_dir,
        "alignment": {"with_势": int(alignment)},
        "notes": notes,
        "spec_version": version,
    }


__all__ = [
    "DEFAULT_STRENGTH_SPEC",
    "DEFAULT_SPEC_VERSION",
    "SEGMENT_COLUMNS",
    "segment_stats",
    "strength_last",
    "strength_profile",
]
