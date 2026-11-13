"""均线组 / 方向 / 力度：守住定义里的每一条。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tdx_quant import fenxingbiduanshi as bs


@pytest.fixture(scope="module")
def close():
    rng = np.random.default_rng(7)
    n = 1200
    drift = np.concatenate([np.full(300, 0.008), np.full(300, -0.009),
                            np.full(300, 0.004), np.full(300, -0.003)])
    return 100 * np.exp(np.cumsum(drift + rng.normal(0, 0.011, n)))


@pytest.fixture(scope="module")
def df(close):
    return pd.DataFrame({"close": close},
                        index=pd.bdate_range("2018-01-01", periods=close.size))


@pytest.fixture(scope="module")
def series(close):
    """分型/笔/段/势的 F / M / S / D / 离差，一次算好复用。"""
    out = {}
    for g in bs.GROUP_ORDER:
        f, m, s = bs.lines(close, g)
        d = bs.direction(f, m, s)
        out[g] = {"f": f, "m": m, "s": s, "d": d, "dev": bs.dev_series(f, m, s, d)}
    return out


# ---------------------------------------------------------------------------
# 一、均线组
# ---------------------------------------------------------------------------
def test_nine_groups_are_power_of_two():
    """定义 §一 的 9 组：快线基准 1、2、4…256，M=2F、S=4F。"""
    assert list(bs.GROUP_BASE) == [f"{b}N" for b in (1, 2, 4, 8, 16, 32, 64, 128, 256)]
    for g, sp in bs.GROUP_SPEC.items():
        for k in ("fast", "mid", "slow"):
            v = sp[k]
            assert v & (v - 1) == 0, f"{g}.{k}={v} 不是 2 的幂"
        assert (sp["fast"], sp["mid"], sp["slow"]) == (sp["fast"], 2 * sp["fast"], 4 * sp["fast"])
    # 表的最后一行：256N 慢线 = MA(C,1024N)
    assert bs.GROUP_SPEC["256N"]["slow"] == 1024


def test_three_sets_are_finite_geometric():
    """同一周期下 3 组分型笔段势，每组公比 4 且都在 9 组表内。"""
    assert bs.GROUP_SETS == {
        "第1组": {"分型": 1, "笔": 4, "段": 16, "势": 64},
        "第2组": {"分型": 2, "笔": 8, "段": 32, "势": 128},
        "第3组": {"分型": 4, "笔": 16, "段": 64, "势": 256},
    }
    names = set(bs.GROUP_BASE)
    for s in bs.GROUP_SETS.values():
        vals = [s[g] for g in bs.GROUP_ORDER]
        assert [b // a for a, b in zip(vals, vals[1:])] == [4, 4, 4]
        for v in vals:
            assert f"{v}N" in names
        # 三组里周期最大的是第 3 组的势：快线 256N，慢线 1024，正好是表的最后一行
        assert max(s["势"] for s in bs.GROUP_SETS.values()) * 4 == 1024


def test_ma_nan_until_window_full(close):
    """样本不足 N 根为 NaN（通达信口径）：第 N 根才有第一个值，此后逐窗口求均值。"""
    _, _, slow = bs.lines(close, "势")          # 第 1 组势组慢线 = MA(C,256)
    assert np.isnan(slow[:255]).all()
    assert np.isclose(slow[255], close[:256].mean())
    assert np.isclose(slow[256], close[1:257].mean())
    assert np.isclose(slow[300], close[45:301].mean())


def test_period_must_be_positive():
    """N 太小把周期四舍五入成 0 时必须报错，不能静默返回全空。"""
    c = np.full(50, 10.0)
    with pytest.raises(ValueError):
        bs.lines_by_base(c, 1, N=0.1)
    with pytest.raises(ValueError):
        bs.lines(c, "分型", N=0.25)        # 1/2/4 × 0.25 → 0/1/1
    bs.lines(c, "分型", N=1.0)             # 正常参数不报错


def test_undefined_direction_gives_no_dev(close):
    """方向未定的根不给离差，也不假累加；翻转当根 W=0，均离差为空（原式除零）。"""
    f, m, s = bs.lines(close, "势")
    d = bs.direction(f, m, s)
    dv = bs.dev_series(f, m, s, d)
    und = d == 0
    assert und.any()
    assert np.isnan(dv["DEV"][und]).all()
    assert np.isnan(dv["SUM_DEV"][und]).all()
    assert np.isnan(dv["MEAN_DEV"][und]).all()
    flip = np.where(np.diff(d) != 0)[0] + 1
    # 翻转当根本段只有 1 根，均离差就是那根的 DEV，不是空
    assert np.isfinite(dv["MEAN_DEV"][flip]).all()
    assert np.allclose(dv["MEAN_DEV"][flip], dv["DEV"][flip])
    assert (dv["WINDOW"][flip] == 1).all()


def test_state_name_separates_missing_and_tie():
    assert bs.state_name(3, 2, 1, 1) == "F>M>S·向上"
    assert bs.state_name(np.nan, 2, 1, 0) == "—·缺线"
    assert bs.state_name(2, 2, 1, 1) == "—·重合·向上"
    assert bs.state_name(2, 2, 1, -1) == "—·重合·向下"
    assert bs.state_name(2, 2, 1, 0) == "—·重合·无方向"


def test_no_fake_overlap_at_head(close):
    """修掉的坑：三线在开头不会因为「取已有样本」而给出同一个值。"""
    f, m, s = bs.lines(close, "势", set_="第3组")   # 256 / 512 / 1024
    assert np.isnan(f[:255]).all() and np.isfinite(f[255])
    assert np.isnan(m[:511]).all() and np.isfinite(m[511])
    assert np.isnan(s[:1023]).all() and np.isfinite(s[1023])
    # 第 1 根若取已有样本，三线都等于收盘价，就是假重合
    assert np.isnan(f[0]) and np.isnan(m[0]) and np.isnan(s[0])


# ---------------------------------------------------------------------------
# 二、方向
# ---------------------------------------------------------------------------
def test_same_high_turns_up():
    f = np.array([3.0, 3.0, 3.0])
    m = np.array([2.0, 2.0, 2.0])
    s = np.array([1.0, 1.0, 1.0])
    assert (bs.direction(f, m, s) == 1).all()


def test_same_low_turns_down():
    f = np.array([1.0, 1.0])
    m = np.array([1.5, 1.5])
    s = np.array([2.0, 2.0])
    assert (bs.direction(f, m, s) == -1).all()


def test_apart_holds_previous():
    """分居时当根不表态：先同高、再分居，方向仍是向上。"""
    f = np.array([3.0, 3.0])
    m = np.array([2.0, 1.0])      # 第二根 M 掉到 S 下方，两线分居
    s = np.array([1.0, 2.0])
    assert list(bs.direction(f, m, s)) == [1.0, 1.0]


def test_equal_does_not_trigger():
    """任一条线与慢线相等，既不同高也不同低，不触发。"""
    f = np.array([3.0, 3.0])
    m = np.array([2.0, 2.0])
    s = np.array([3.0, 3.0])
    assert (bs.direction(f, m, s) == 0).all()


def test_no_direction_before_first_event(series):
    """开头的 0 只出现在第一个事件之前，之后永不复现。"""
    for g, v in series.items():
        d = v["d"]
        nz = np.where(d != 0)[0]
        assert nz.size > 0, f"{g} 全程没有出现方向"
        assert (d[nz[0]:] != 0).all(), f"{g} 有方向之后又回到了 0"


def test_direction_bar_agrees(series):
    """VALUEWHEN 写法与锁存写法逐根一致。"""
    for g, v in series.items():
        assert np.array_equal(bs.direction_bar(v["f"], v["m"], v["s"]), v["d"])


# ---------------------------------------------------------------------------
# 三、完全分类
# ---------------------------------------------------------------------------
def test_same_side_direction_is_forced(series):
    """两线同在 S 一侧 → 方向必须等于那一侧，0 例外。"""
    for g, v in series.items():
        f, m, s, d = v["f"], v["m"], v["s"], v["d"]
        b, c = np.sign(f - s), np.sign(m - s)
        same = (b * c) > 0
        assert np.array_equal(d[same], b[same]), f"{g} 同侧却配了反方向"


def test_apart_never_flips(series):
    """两线分居 → 方向必须沿用上一根。"""
    for g, v in series.items():
        f, m, s, d = v["f"], v["m"], v["s"], v["d"]
        b, c = np.sign(f - s), np.sign(m - s)
        apart = ((b * c) < 0)
        apart[0] = False
        assert np.array_equal(d[apart], d[:-1][apart[1:]]), f"{g} 分居却改了向"


def test_only_eight_states_appear(series):
    """6 种排列 × 2 方向 = 12 格，只有 8 格成立；两线同侧配反向的 4 格永不出现。"""
    seen = set()
    for g, v in series.items():
        f, m, s, d = v["f"], v["m"], v["s"], v["d"]
        for i in np.where(d != 0)[0]:
            p = bs.perm(f[i], m[i], s[i])
            if p != "—":
                seen.add((p, int(d[i])))
    impossible = {("F>M>S", -1), ("M>F>S", -1), ("S>M>F", 1), ("S>F>M", 1)}
    assert not (seen & impossible), f"出现了不可能的组合：{seen & impossible}"
    assert len(seen) <= 8


def test_perm_and_state_name():
    assert bs.perm(3, 2, 1) == "F>M>S"
    assert bs.perm(2, 3, 1) == "M>F>S"
    assert bs.perm(1, 2, 3) == "S>M>F"
    assert bs.perm(2, 1, 3) == "S>F>M"
    assert bs.perm(3, 1, 2) == "F>S>M"
    assert bs.perm(1, 3, 2) == "M>S>F"
    assert bs.perm(2, 2, 1) == "—"
    assert bs.state_name(3, 2, 1, 1) == "F>M>S·向上"
    assert bs.state_name(1, 2, 3, -1) == "S>M>F·向下"


# ---------------------------------------------------------------------------
# 四、离差
# ---------------------------------------------------------------------------
def test_dev_follows_direction(series):
    for g, v in series.items():
        f, m, s, d = v["f"], v["m"], v["s"], v["d"]
        want = np.where(d > 0, np.maximum(f, m) - s, np.minimum(f, m) - s)
        got = v["dev"]["DEV"]
        ok = np.isfinite(got) & np.isfinite(want)
        assert ok.sum() > 100
        assert np.allclose(got[ok], want[ok])
        # 缺线的根（开头样本不足）必须留空，不能补 0
        assert np.isnan(got[~np.isfinite(want)]).all()


def test_sum_and_mean_window(series):
    """W 是本段根数：段内几根就加几根、除几根，含翻转当根。"""
    v = series["笔"]
    d, dev = v["d"], v["dev"]
    win, sd, md = dev["WINDOW"], dev["SUM_DEV"], dev["MEAN_DEV"]
    idxs = [i for i in range(300, d.size) if win[i] >= 5][:5]
    assert idxs, "样本里找不到足够长的区间"
    for i in idxs:
        k = int(win[i])
        assert np.isclose(sd[i], dev["DEV"][i - k + 1: i + 1].sum())
        assert np.isclose(md[i], sd[i] / k)


def test_window_resets_on_flip(series):
    """翻转当根本段根数回到 1，此后逐根加一。"""
    for g, v in series.items():
        d, win = v["d"], v["dev"]["WINDOW"]
        flips = np.where(np.diff(d) != 0)[0] + 1
        assert (win[flips] == 1).all(), f"{g} 翻转当根的窗口不为 1"
        for i in flips:                      # 下一根方向没再变，窗口才该是 2
            if i + 1 < win.size and d[i + 1] == d[i]:
                assert win[i + 1] == 2, f"{g} 翻转后一根窗口不为 2"


# ---------------------------------------------------------------------------
# 五、无未来函数
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("group", bs.GROUP_ORDER)
def test_no_lookahead(close, group):
    """截到 t+1 重算，末根读数必须与全序列第 t 根完全相同。"""
    f, m, s = bs.lines(close, group)
    d = bs.direction(f, m, s)
    dv = bs.dev_series(f, m, s, d)
    for t in (400, 800, 1100, close.size - 1):
        f2, m2, s2 = bs.lines(close[: t + 1], group)
        d2 = bs.direction(f2, m2, s2)
        dv2 = bs.dev_series(f2, m2, s2, d2)
        assert d2[-1] == d[t]
        assert np.isclose(dv2["DEV"][-1], dv["DEV"][t], equal_nan=True)
        assert np.isclose(dv2["SUM_DEV"][-1], dv["SUM_DEV"][t], equal_nan=True)
        assert np.isclose(dv2["MEAN_DEV"][-1], dv["MEAN_DEV"][t], equal_nan=True)


# ---------------------------------------------------------------------------
# 六、分型/笔/段/势 汇总
# ---------------------------------------------------------------------------
def test_analyze_returns_four_groups(df):
    a = bs.analyze(df)
    assert set(a) == {"分型", "笔", "段", "势"}
    for g, r in a.items():
        assert r.group == g
        assert r.direction in (-1, 0, 1)
        assert r.p == bs.GROUP_SETS["第1组"][g]


def test_valid_flag(df):
    """valid 只看 b、c 是否为 0 且方向是否已定。"""
    for r in bs.analyze(df).values():
        assert r.valid == (r.b != 0 and r.c != 0 and r.direction != 0)


def test_resonance(df):
    a = bs.analyze(df)
    assert bs.resonance(a) in ("四项同向", "分歧", "含无方向")


# ---------------------------------------------------------------------------
# 七、8 类分段
# ---------------------------------------------------------------------------
def test_class_series_only_uses_defined_labels(close):
    """逐根标签只允许 8 类 + 两种标记：缺线、三线重合。"""
    allowed = {
        "F>M>S·向上", "M>F>S·向上", "S>M>F·向下", "S>F>M·向下",
        "F>S>M·向上", "F>S>M·向下", "M>S>F·向上", "M>S>F·向下",
        "—·缺线",
    } | {f"—·重合·{d}" for d in ("向上", "向下", "无方向")}
    for g in bs.GROUP_ORDER:
        assert set(bs.class_series(close, g)) <= allowed


def test_segments_cover_every_bar_without_gap(close):
    """分段首尾相接，根数合计等于总根数，且同类不相邻。"""
    for g in bs.GROUP_ORDER:
        s = bs.segments(close, g)
        assert int(s["start"].iloc[0]) == 0
        assert int(s["end"].iloc[-1]) == close.size - 1
        assert int(s["bars"].sum()) == close.size
        for a, b in zip(s["end"][:-1], s["start"][1:]):
            assert int(b) == int(a) + 1
        assert (s["label"] != s["label"].shift()).iloc[1:].all()
