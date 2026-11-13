"""性质测试：无未来函数（截断不变性）、翻转当根同时同侧、方向状态机、8 类全覆盖。

全部离线、确定性、无打印。
"""
from __future__ import annotations

import math

import numpy as np
import pytest

import tas.engine.fenxingbiduanshi as bs

SETS = ["第1组", "第2组", "第3组"]
GROUPS = list(bs.GROUP_ORDER)

_EIGHT_CLASSES = {
    "F>M>S·向上", "M>F>S·向上", "S>M>F·向下", "S>F>M·向下",
    "F>S>M·向上", "F>S>M·向下", "M>S>F·向上", "M>S>F·向下",
}


def _view(close: np.ndarray, set_: str, group: str) -> dict:
    """一组均线在整段序列上的三线 / 方向 / 离差。"""
    f, m, s = bs.lines(close, group, set_=set_)
    d = bs.direction(f, m, s)
    dv = bs.dev_series(f, m, s, d)
    return {"f": f, "m": m, "s": s, "d": d, "dv": dv}


@pytest.fixture(scope="module")
def views(synthetic_close):
    """12 个格子（3 组 × 4 层）的全序列读数，只算一次。"""
    return {(set_, g): _view(synthetic_close, set_, g) for set_ in SETS for g in GROUPS}


# ---------------------------------------------------------------------------
# 无未来函数：截断不变性
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_truncation_prefix_invariance(synthetic_close, set_, group):
    """截掉末尾若干根后重算，前面每一根的三线 / 方向 / 离差都不得变化。"""
    close = synthetic_close
    full = _view(close, set_, group)
    for t in (400, 900, close.size - 1):
        sub = close[: t + 1]
        part = _view(sub, set_, group)
        assert np.array_equal(part["f"], full["f"][: t + 1], equal_nan=True)
        assert np.array_equal(part["m"], full["m"][: t + 1], equal_nan=True)
        assert np.array_equal(part["s"], full["s"][: t + 1], equal_nan=True)
        assert np.array_equal(part["d"], full["d"][: t + 1])
        for key in ("DEV", "SUM_DEV", "MEAN_DEV", "WINDOW"):
            assert np.array_equal(part["dv"][key], full["dv"][key][: t + 1],
                                  equal_nan=True), f"{set_}/{group} {key} 截断后变化"


@pytest.mark.parametrize("set_", SETS)
def test_truncation_class_series_invariance(synthetic_close, set_):
    close = synthetic_close
    for g in GROUPS:
        full = bs.class_series(close, g, set_=set_)
        for t in (500, 1200, close.size - 1):
            part = bs.class_series(close[: t + 1], g, set_=set_)
            assert list(part) == list(full[: t + 1])


def _expected_state(view: dict, i: int) -> dict:
    """按基线公式从全序列推出第 i 根的 GroupState 字段（用于截断一致性）。"""
    f, m, s, d = view["f"], view["m"], view["s"], view["d"]
    dv = view["dv"]
    md = dv["MEAN_DEV"]
    # 只看前缀：第 i 根之后出现的翻转不得影响第 i 根的读数
    prefix = d[: i + 1]
    change = np.where(np.diff(prefix) != 0)[0]
    since = int(i - change[-1]) if change.size else (i + 1 if d[i] != 0 else 0)
    a_now = abs(md[i])
    a_prev = abs(md[i - 1]) if i > 0 else np.nan
    mom = "—"
    if since > 0 and np.isfinite(a_now) and np.isfinite(a_prev):
        if a_now > a_prev:
            mom = "增强"
        elif a_now < a_prev:
            mom = "衰减"
        else:
            mom = "持平"
    sg = bs.signs(f, m, s)
    return {
        "f": float(f[i]), "m": float(m[i]), "s": float(s[i]),
        "b": int(sg["b"][i]), "c": int(sg["c"][i]), "a": int(sg["a"][i]),
        "direction": int(d[i]),
        "bars_since_flip": since, "flips": int(change.size),
        "dev": float(dv["DEV"][i]), "sum_dev": float(dv["SUM_DEV"][i]),
        "mean_dev": float(md[i]), "momentum": mom,
        "valid": bool(sg["b"][i] != 0 and sg["c"][i] != 0 and d[i] != 0),
    }


def _same_float(x: float, y: float) -> bool:
    """严格相等，NaN 视为相等（截断重算应与全序列逐位相同）。"""
    x = float(x)
    y = float(y)
    if math.isnan(x) or math.isnan(y):
        return math.isnan(x) and math.isnan(y)
    return x == y


@pytest.mark.parametrize("set_", SETS)
def test_analyze_has_no_lookahead(synthetic_df, views, set_):
    """截到 t+1 重算，analyze 的每个字段都必须等于全序列第 t 根的真值。"""
    close = synthetic_df["close"].to_numpy(dtype=float)
    for t in (500, 1000, close.size - 1):
        a = bs.analyze(synthetic_df.iloc[: t + 1], N=1.0, set_=set_)
        for g in GROUPS:
            want = _expected_state(views[(set_, g)], t)
            got = a[g]
            assert _same_float(got.f, want["f"])
            assert _same_float(got.m, want["m"])
            assert _same_float(got.s, want["s"])
            assert got.b == want["b"] and got.c == want["c"] and got.a == want["a"]
            assert got.direction == want["direction"]
            assert got.bars_since_flip == want["bars_since_flip"]
            assert got.flips == want["flips"]
            assert _same_float(got.dev, want["dev"])
            assert _same_float(got.sum_dev, want["sum_dev"])
            assert _same_float(got.mean_dev, want["mean_dev"])
            assert got.momentum == want["momentum"]
            assert got.valid == want["valid"]


# ---------------------------------------------------------------------------
# 翻转当根必为「同时同侧」
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_flip_bar_is_same_side(views, set_, group):
    """每一次方向翻转，当根 F、M 必须同时在 S 的同一侧。"""
    v = views[(set_, group)]
    f, m, s, d = v["f"], v["m"], v["s"], v["d"]
    flips = np.where(np.diff(d) != 0)[0] + 1
    assert flips.size > 0, f"{set_}/{group} 全程没有翻转"
    live = np.isfinite(f[flips]) & np.isfinite(m[flips]) & np.isfinite(s[flips])
    assert live.all()
    up = d[flips] > 0
    assert (f[flips][up] > s[flips][up]).all()
    assert (m[flips][up] > s[flips][up]).all()
    down = d[flips] < 0
    assert (f[flips][down] < s[flips][down]).all()
    assert (m[flips][down] < s[flips][down]).all()


# ---------------------------------------------------------------------------
# 方向状态机不变量
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_direction_state_machine(views, set_, group):
    """0 只在开头；同侧必同向；分居不动；方向只有 ±1/0。"""
    v = views[(set_, group)]
    f, m, s, d = v["f"], v["m"], v["s"], v["d"]
    assert set(np.unique(d)) <= {-1.0, 0.0, 1.0}

    first = np.where(d != 0)[0]
    assert first.size > 0
    assert (d[first[0]:] != 0).all()

    live = np.isfinite(f) & np.isfinite(m) & np.isfinite(s)
    b = np.sign(f - s)
    c = np.sign(m - s)
    same = (b * c > 0) & live
    assert np.array_equal(d[same], b[same])

    apart = (b * c < 0) & live
    apart[0] = False
    assert np.array_equal(d[apart], d[:-1][apart[1:]])


# ---------------------------------------------------------------------------
# 8 类覆盖
# ---------------------------------------------------------------------------
def test_eight_classes_all_appear(synthetic_close):
    """三组四层共 12 个格子里，8 类中的每一类都至少有一根。"""
    seen = set()
    for set_ in SETS:
        for g in GROUPS:
            labels = bs.class_series(synthetic_close, g, set_=set_)
            seen.update(str(x) for x in labels if not str(x).startswith("—"))
    assert _EIGHT_CLASSES <= seen, f"缺失类别：{_EIGHT_CLASSES - seen}"


def test_impossible_combinations_never_appear(synthetic_close):
    """同侧却配反向的 4 种组合永不出现。"""
    impossible = {("F>M>S", -1), ("M>F>S", -1), ("S>M>F", 1), ("S>F>M", 1)}
    seen = set()
    for set_ in SETS:
        for g in GROUPS:
            labels = bs.class_series(synthetic_close, g, set_=set_)
            for lab in labels:
                lab = str(lab)
                if lab.startswith("—"):
                    continue
                perm_text, dir_text = lab.split("·")
                seen.add((perm_text, 1 if dir_text == "向上" else -1))
    assert not (seen & impossible)
    assert len(seen) == 8
