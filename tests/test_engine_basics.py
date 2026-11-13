"""均线组 / 方向 / 8 类 / 离差 / 分段 / analyze 的基础口径。

全部离线、确定性、无打印。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import tas.engine.fenxingbiduanshi as bs


# ---------------------------------------------------------------------------
# 一、均线组
# ---------------------------------------------------------------------------
def test_group_tables():
    """定义 §一 的 9 组 + 3 组分型笔段势。"""
    assert bs.GROUP_ORDER == ("分型", "笔", "段", "势")
    assert list(bs.GROUP_BASE) == [f"{b}N" for b in (1, 2, 4, 8, 16, 32, 64, 128, 256)]
    for g, sp in bs.GROUP_SPEC.items():
        assert (sp["fast"], sp["mid"], sp["slow"]) == (sp["fast"], 2 * sp["fast"], 4 * sp["fast"])
        assert sp["fast"] & (sp["fast"] - 1) == 0
    assert bs.GROUP_SPEC["256N"]["slow"] == 1024
    assert bs.GROUP_SETS == {
        "第1组": {"分型": 1, "笔": 4, "段": 16, "势": 64},
        "第2组": {"分型": 2, "笔": 8, "段": 32, "势": 128},
        "第3组": {"分型": 4, "笔": 16, "段": 64, "势": 256},
    }


def test_lines_periods_and_warmup(synthetic_close):
    """lines 取的是 MA(C,p) / MA(C,2p) / MA(C,4p)，前 N−1 根为 NaN。"""
    close = synthetic_close
    for set_, spec in bs.GROUP_SETS.items():
        for g in bs.GROUP_ORDER:
            p = spec[g]
            f, m, s = bs.lines(close, g, set_=set_)
            assert f.size == close.size
            for arr, k in ((f, p), (m, 2 * p), (s, 4 * p)):
                assert np.isnan(arr[: k - 1]).all(), (set_, g, k)
                assert np.isfinite(arr[k - 1])
                assert arr[k - 1] == pytest.approx(close[:k].mean())


def test_lines_by_base_rejects_zero_period():
    c = np.full(50, 10.0)
    with pytest.raises(ValueError):
        bs.lines_by_base(c, 1, N=0.1)
    with pytest.raises(ValueError):
        bs.lines(c, "分型", N=0.25)
    bs.lines(c, "分型", N=1.0)


def test_lines_by_base_matches_group_spec(synthetic_close):
    close = synthetic_close
    for g in bs.GROUP_ORDER:
        f, m, s = bs.lines(close, g)
        f2, m2, s2 = bs.lines_by_base(close, bs.GROUP_SETS["第1组"][g])
        assert np.array_equal(f, f2, equal_nan=True)
        assert np.array_equal(m, m2, equal_nan=True)
        assert np.array_equal(s, s2, equal_nan=True)


# ---------------------------------------------------------------------------
# 二、方向
# ---------------------------------------------------------------------------
def test_direction_same_high_turns_up():
    f = np.array([3.0, 3.0, 3.0])
    m = np.array([2.0, 2.0, 2.0])
    s = np.array([1.0, 1.0, 1.0])
    assert (bs.direction(f, m, s) == 1).all()


def test_direction_same_low_turns_down():
    f = np.array([1.0, 1.0])
    m = np.array([1.5, 1.5])
    s = np.array([2.0, 2.0])
    assert (bs.direction(f, m, s) == -1).all()


def test_direction_apart_holds_previous():
    f = np.array([3.0, 3.0])
    m = np.array([2.0, 1.0])
    s = np.array([1.0, 2.0])
    assert list(bs.direction(f, m, s)) == [1.0, 1.0]


def test_direction_equal_does_not_trigger():
    f = np.array([3.0, 3.0])
    m = np.array([2.0, 2.0])
    s = np.array([3.0, 3.0])
    assert (bs.direction(f, m, s) == 0).all()


def test_direction_relative_epsilon():
    """数学相等、仅末位浮点噪声 → 不触发。"""
    f = np.array([3.0, 3.0])
    m = np.array([2.0, 2.0])
    s = np.array([3.0, 3.0 + 1e-13])
    assert (bs.direction(f, m, s) == 0).all()


@pytest.mark.parametrize("set_", ["第1组", "第2组", "第3组"])
def test_direction_matches_valuewhen(synthetic_close, set_):
    """锁存写法与 VALUEWHEN 写法逐根一致。"""
    close = synthetic_close
    for g in bs.GROUP_ORDER:
        f, m, s = bs.lines(close, g, set_=set_)
        assert np.array_equal(bs.direction(f, m, s), bs.direction_bar(f, m, s))


def test_zero_direction_only_at_head(synthetic_close):
    """0 只出现在首个方向事件之前，之后永不复现。"""
    close = synthetic_close
    for set_ in bs.GROUP_SETS:
        for g in bs.GROUP_ORDER:
            f, m, s = bs.lines(close, g, set_=set_)
            d = bs.direction(f, m, s)
            nz = np.where(d != 0)[0]
            assert nz.size > 0
            assert (d[nz[0]:] != 0).all()


# ---------------------------------------------------------------------------
# 三、完全分类
# ---------------------------------------------------------------------------
def test_perm_six_orders_and_tie():
    assert bs.perm(3, 2, 1) == "F>M>S"
    assert bs.perm(2, 3, 1) == "M>F>S"
    assert bs.perm(1, 2, 3) == "S>M>F"
    assert bs.perm(2, 1, 3) == "S>F>M"
    assert bs.perm(3, 1, 2) == "F>S>M"
    assert bs.perm(1, 3, 2) == "M>S>F"
    assert bs.perm(2, 2, 1) == "—"
    assert bs.perm(2, 1, 2) == "—"


def test_state_name_variants():
    assert bs.state_name(3, 2, 1, 1) == "F>M>S·向上"
    assert bs.state_name(1, 2, 3, -1) == "S>M>F·向下"
    assert bs.state_name(np.nan, 2, 1, 0) == "—·缺线"
    assert bs.state_name(2, 2, 1, 1) == "—·重合·向上"
    assert bs.state_name(2, 2, 1, -1) == "—·重合·向下"
    assert bs.state_name(2, 2, 1, 0) == "—·重合·无方向"


def test_class_series_only_defined_labels(synthetic_close):
    """逐根标签只允许 8 类 + 缺线 + 重合（三种方向）标记。"""
    allowed = {
        "F>M>S·向上", "M>F>S·向上", "S>M>F·向下", "S>F>M·向下",
        "F>S>M·向上", "F>S>M·向下", "M>S>F·向上", "M>S>F·向下",
        "—·缺线",
    } | {f"—·重合·{d}" for d in ("向上", "向下", "无方向")}
    for set_ in bs.GROUP_SETS:
        assert set(bs.class_series(synthetic_close, "段", set_=set_)) <= allowed


def test_same_side_direction_is_forced(synthetic_close):
    """两线同在 S 一侧 → 方向必须等于那一侧。"""
    close = synthetic_close
    for set_ in bs.GROUP_SETS:
        for g in bs.GROUP_ORDER:
            f, m, s = bs.lines(close, g, set_=set_)
            d = bs.direction(f, m, s)
            b = np.sign(f - s)
            c = np.sign(m - s)
            live = np.isfinite(f) & np.isfinite(m) & np.isfinite(s)
            same = (b * c > 0) & live
            assert np.array_equal(d[same], b[same])


def test_apart_never_flips(synthetic_close):
    """两线分居 → 方向沿用上一根。"""
    close = synthetic_close
    for set_ in bs.GROUP_SETS:
        for g in bs.GROUP_ORDER:
            f, m, s = bs.lines(close, g, set_=set_)
            d = bs.direction(f, m, s)
            b = np.sign(f - s)
            c = np.sign(m - s)
            apart = (b * c < 0)
            apart[0] = False
            assert np.array_equal(d[apart], d[:-1][apart[1:]])


# ---------------------------------------------------------------------------
# 四、离差
# ---------------------------------------------------------------------------
def test_dev_follows_direction(synthetic_close):
    close = synthetic_close
    for set_ in bs.GROUP_SETS:
        for g in bs.GROUP_ORDER:
            f, m, s = bs.lines(close, g, set_=set_)
            d = bs.direction(f, m, s)
            dv = bs.dev_series(f, m, s, d)
            want = np.where(d > 0, np.maximum(f, m) - s, np.minimum(f, m) - s)
            got = dv["DEV"]
            ok = np.isfinite(got) & np.isfinite(want)
            assert ok.sum() > 100
            assert np.allclose(got[ok], want[ok])
            assert np.isnan(got[~np.isfinite(want)]).all()


def test_undefined_direction_gives_no_dev(synthetic_close):
    close = synthetic_close
    f, m, s = bs.lines(close, "势")
    d = bs.direction(f, m, s)
    dv = bs.dev_series(f, m, s, d)
    und = d == 0
    assert und.any()
    assert np.isnan(dv["DEV"][und]).all()
    assert np.isnan(dv["SUM_DEV"][und]).all()
    assert np.isnan(dv["MEAN_DEV"][und]).all()


def test_window_and_sum_mean(synthetic_close):
    """W 是本段根数：段内几根就加几根、除几根，含翻转当根。"""
    close = synthetic_close
    v = bs.lines(close, "笔")
    d = bs.direction(*v)
    dv = bs.dev_series(*v, d)
    win, sd, md, dev = dv["WINDOW"], dv["SUM_DEV"], dv["MEAN_DEV"], dv["DEV"]
    flips = np.where(np.diff(d) != 0)[0] + 1
    assert (win[flips] == 1).all()
    assert np.allclose(md[flips], dev[flips], equal_nan=True)
    idxs = [i for i in range(300, d.size) if win[i] >= 5][:5]
    assert idxs
    for i in idxs:
        k = int(win[i])
        assert sd[i] == pytest.approx(np.nansum(dev[i - k + 1: i + 1]))
        assert md[i] == pytest.approx(sd[i] / k)


# ---------------------------------------------------------------------------
# 五、分段与单根读数
# ---------------------------------------------------------------------------
def test_segments_cover_every_bar_without_gap(synthetic_close):
    close = synthetic_close
    for g in bs.GROUP_ORDER:
        s = bs.segments(close, g)
        assert int(s["start"].iloc[0]) == 0
        assert int(s["end"].iloc[-1]) == close.size - 1
        assert int(s["bars"].sum()) == close.size
        for a, b in zip(s["end"][:-1], s["start"][1:]):
            assert int(b) == int(a) + 1
        assert (s["label"] != s["label"].shift()).iloc[1:].all()


def test_segments_change_formula(synthetic_close):
    """change% = 段内末收相对段首收的涨跌幅；单根段记 0。"""
    close = synthetic_close
    s = bs.segments(close, "段")
    for _, row in s.iterrows():
        a, b = int(row["start"]), int(row["end"])
        if b > a:
            assert row["change"] == pytest.approx((close[b] / close[a] - 1) * 100)
        else:
            assert row["change"] == 0.0
    assert s["bars"].iloc[0] >= 1


def test_segments_empty_input():
    out = bs.segments(np.array([], dtype=float), "段")
    assert len(out) == 0
    assert list(out.columns) == ["start", "end", "label", "bars", "change"]


def test_analyze_returns_four_groups(synthetic_df):
    a = bs.analyze(synthetic_df)
    assert set(a) == set(bs.GROUP_ORDER)
    assert list(a) == list(bs.GROUP_ORDER)
    for g, r in a.items():
        assert r.group == g
        assert r.p == bs.GROUP_SETS["第1组"][g]
        assert r.direction in (-1, 0, 1)
        assert r.momentum in ("增强", "衰减", "持平", "—")
        assert r.dir_txt in ("向上", "向下", "无方向")
        assert r.valid == (r.b != 0 and r.c != 0 and r.direction != 0)
        d = r.as_dict()
        assert set(d) == {
            "group", "p", "f", "m", "s", "b", "c", "a",
            "direction", "dir_txt", "perm", "state_txt",
            "dev", "sum_dev", "mean_dev", "momentum",
            "bars_since_flip", "flips", "valid",
        }
        assert d["direction"] == r.direction
        assert d["state_txt"] == r.state_txt


def test_level_readings_is_alias_of_analyze(synthetic_df):
    a = bs.analyze(synthetic_df)
    b = bs.level_readings(synthetic_df)
    assert set(a) == set(b)
    for g in bs.GROUP_ORDER:
        assert a[g].as_dict() == b[g].as_dict()


def test_resonance(synthetic_df):
    a = bs.analyze(synthetic_df)
    r = bs.resonance(a)
    assert r in ("四项同向", "分歧", "含无方向")
    dirs = {a[g].direction for g in bs.GROUP_ORDER}
    if 0 in dirs:
        assert r == "含无方向"
    elif len(dirs) == 1:
        assert r == "四项同向"
    else:
        assert r == "分歧"
