"""力度：段统计字段、力度读数、四层汇总与 spec 覆盖。

全部离线、确定性、无打印。
"""
from __future__ import annotations

import math
import re

import numpy as np
import pandas as pd
import pytest

import tas.engine.fenxingbiduanshi as bs
from tas.engine import strength as st

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LEVELS = list(bs.GROUP_ORDER)


def _label_dir(label: str) -> int:
    if label.endswith("向上"):
        return 1
    if label.endswith("向下"):
        return -1
    return 0


def _arrays(df, level: str):
    close = df["close"].to_numpy(dtype=float)
    f, m, s = bs.lines(close, level)
    d = bs.direction(f, m, s)
    dv = bs.dev_series(f, m, s, d)
    return close, s, d, dv


# ---------------------------------------------------------------------------
# 4.1 段统计
# ---------------------------------------------------------------------------
def test_segment_stats_columns(synthetic_df):
    for level in LEVELS:
        s = st.segment_stats(synthetic_df, level)
        assert list(s.columns) == list(st.SEGMENT_COLUMNS)
        assert (s["level"] == level).all()


def test_segment_stats_covers_every_bar(synthetic_df):
    n = len(synthetic_df)
    for level in LEVELS:
        s = st.segment_stats(synthetic_df, level)
        assert int(s["start_pos"].iloc[0]) == 0
        assert int(s["end_pos"].iloc[-1]) == n - 1
        assert int(s["bars"].sum()) == n
        assert (s["bars"] == s["end_pos"] - s["start_pos"] + 1).all()
        for prev_end, nxt_start in zip(s["end_pos"][:-1], s["start_pos"][1:]):
            assert int(nxt_start) == int(prev_end) + 1
        assert (s["label"] != s["label"].shift()).iloc[1:].all()


def test_segment_stats_dates_and_direction(synthetic_df):
    index = synthetic_df.index
    for level in LEVELS:
        s = st.segment_stats(synthetic_df, level)
        close, slow, d, _ = _arrays(synthetic_df, level)
        for _, row in s.iterrows():
            a, b = int(row["start_pos"]), int(row["end_pos"])
            assert row["start_date"] == index[a].strftime("%Y-%m-%d")
            assert row["end_date"] == index[b].strftime("%Y-%m-%d")
            assert DATE_RE.match(row["start_date"])
            assert DATE_RE.match(row["end_date"])
            assert int(row["direction"]) == _label_dir(str(row["label"]))
            assert int(row["direction"]) == int(d[b])
            # 段内方向恒定（标签含方向，缺线段为 0）
            assert (d[a:b + 1] == d[b]).all()


def test_segment_stats_numeric_fields(synthetic_df):
    close = synthetic_df["close"].to_numpy(dtype=float)
    for level in LEVELS:
        s = st.segment_stats(synthetic_df, level)
        _, slow, _, dv = _arrays(synthetic_df, level)
        for _, row in s.iterrows():
            a, b = int(row["start_pos"]), int(row["end_pos"])
            bars = b - a + 1
            assert int(row["bars"]) == bars
            if np.isnan(row["dev_last"]):
                assert np.isnan(dv["DEV"][b])
            else:
                assert row["dev_last"] == dv["DEV"][b]
            seg_dev = dv["DEV"][a:b + 1]
            if np.isfinite(seg_dev).any():
                want_sum = float(np.nansum(seg_dev))
                assert row["sum_dev"] == want_sum
                assert row["mean_dev"] == want_sum / bars
                s_end = float(slow[b])
                if np.isfinite(s_end) and abs(s_end) >= 1e-12:
                    assert row["mean_dev_rel"] == abs(row["mean_dev"]) / abs(s_end)
                else:
                    assert math.isnan(row["mean_dev_rel"])
            else:
                assert math.isnan(row["sum_dev"])
                assert math.isnan(row["mean_dev"])
                assert math.isnan(row["mean_dev_rel"])
            if b > a:
                assert row["change_pct"] == pytest.approx((close[b] / close[a] - 1) * 100)
            else:
                assert row["change_pct"] == 0.0


def test_segment_stats_is_current(synthetic_df):
    for level in LEVELS:
        s = st.segment_stats(synthetic_df, level)
        assert bool(s["is_current"].iloc[-1]) is True
        assert not any(bool(x) for x in s["is_current"].iloc[:-1])


def test_segment_stats_rejects_bad_level(synthetic_df):
    with pytest.raises(ValueError):
        st.segment_stats(synthetic_df, "周线")


def test_segment_stats_accepts_barframe(synthetic_df, synthetic_bars):
    for level in ("段", "势"):
        a = st.segment_stats(synthetic_df, level)
        b = st.segment_stats(synthetic_bars, level)
        pd.testing.assert_frame_equal(a, b, check_exact=True)


def test_segment_stats_truncation_invariance(synthetic_df):
    """截掉末尾后，t 之前已结束的段必须逐字段不变（无未来函数）。"""
    t = 1000
    full = st.segment_stats(synthetic_df, "段")
    trunc = st.segment_stats(synthetic_df.iloc[: t + 1], "段")
    assert len(trunc) >= 2
    n_tr = len(trunc)
    cols = [c for c in st.SEGMENT_COLUMNS if c != "is_current"]
    pd.testing.assert_frame_equal(
        full.iloc[: n_tr - 1][cols].reset_index(drop=True),
        trunc.iloc[: n_tr - 1][cols].reset_index(drop=True),
        check_exact=True,
    )
    # 被截断的末段起点与全量同一段起点一致
    assert int(trunc["start_pos"].iloc[-1]) == int(full["start_pos"].iloc[n_tr - 1])


# ---------------------------------------------------------------------------
# 4.2 力度读数
# ---------------------------------------------------------------------------
def test_strength_last_fields_and_manual_values(synthetic_df):
    for level in LEVELS:
        r = st.strength_last(synthetic_df, level)
        assert set(r) == {
            "level", "direction", "power", "power_prev_same", "ratio_prev_same",
            "power_prev_opposite", "ratio_prev_opposite", "momentum", "state",
            "flags", "spec_version", "segments",
        }
        assert r["level"] == level
        assert isinstance(r["flags"], list) and all(isinstance(x, str) for x in r["flags"])
        assert r["spec_version"] == st.DEFAULT_SPEC_VERSION

        s = st.segment_stats(synthetic_df, level)
        assert r["segments"] == len(s)
        last = s.iloc[-1]
        assert r["direction"] == int(last["direction"])
        # 数值项要么 None、要么有限浮点（契约层 None→null，不允许 NaN）
        for key in ("power", "power_prev_same", "ratio_prev_same",
                    "power_prev_opposite", "ratio_prev_opposite"):
            v = r[key]
            assert v is None or (isinstance(v, float) and math.isfinite(v)), key

        if int(last["direction"]) == 0:
            assert r["state"] == "—"
            assert "无方向" in r["flags"]
            continue

        want_power = None if not math.isfinite(float(last["mean_dev_rel"])) else float(last["mean_dev_rel"])
        assert r["power"] == want_power

        def prev_power(want_dir: int):
            prior = s.iloc[:-1]
            prior = prior[prior["direction"] == want_dir]
            if prior.empty:
                return None
            v = float(prior.iloc[-1]["mean_dev_rel"])
            return v if math.isfinite(v) else None

        assert r["power_prev_same"] == prev_power(int(last["direction"]))
        assert r["power_prev_opposite"] == prev_power(-int(last["direction"]))

        def ratio(cur, prev):
            return None if cur is None or prev is None or prev == 0 else cur / prev

        assert r["ratio_prev_same"] == ratio(r["power"], r["power_prev_same"])
        assert r["ratio_prev_opposite"] == ratio(r["power"], r["power_prev_opposite"])

        # state 分档按默认阈值
        rate = r["ratio_prev_same"]
        if rate is None:
            assert r["state"] == "—"
        elif rate >= st.DEFAULT_STRENGTH_SPEC["very_strong_ratio"]:
            assert r["state"] == "极强"
        elif rate >= st.DEFAULT_STRENGTH_SPEC["strong_ratio"]:
            assert r["state"] == "强"
        elif rate >= st.DEFAULT_STRENGTH_SPEC["weak_ratio"]:
            assert r["state"] == "中"
        elif rate >= st.DEFAULT_STRENGTH_SPEC["very_weak_ratio"]:
            assert r["state"] == "弱"
        else:
            assert r["state"] == "极弱"


def test_strength_momentum_matches_analyze(synthetic_df):
    a = bs.analyze(synthetic_df)
    for level in LEVELS:
        assert st.strength_last(synthetic_df, level)["momentum"] == a[level].momentum


def test_strength_last_accepts_barframe(synthetic_df, synthetic_bars):
    for level in LEVELS:
        assert st.strength_last(synthetic_df, level) == st.strength_last(synthetic_bars, level)


def test_strength_flags_rules(synthetic_df):
    r = st.strength_last(synthetic_df, "段")
    mom = r["momentum"]
    flags = r["flags"]
    if "无方向" in flags:
        pytest.skip("合成样本末期段无方向，flags 规则由其它用例覆盖")
    if mom == "增强":
        assert "力度增强" in flags
    if mom == "衰减":
        assert "力度衰减" in flags
        if r["ratio_prev_same"] is not None and r["ratio_prev_same"] < st.DEFAULT_STRENGTH_SPEC["weak_ratio"]:
            assert "同向力度衰减" in flags
    rate_opp = r["ratio_prev_opposite"]
    if rate_opp is not None and rate_opp > st.DEFAULT_STRENGTH_SPEC["strong_ratio"]:
        assert "反向力度占优" in flags
    assert ("力度增强" in flags) != ("力度衰减" in flags) or mom == "—"


def test_strength_spec_overrides(synthetic_df):
    base = st.strength_last(synthetic_df, "段")
    assert base["ratio_prev_same"] is not None, "合成样本应存在上一个同向段，供 ratio 测试"
    labels = st.DEFAULT_STRENGTH_SPEC["state_labels"]

    # 完整规格 dict（带顶层 params / spec_version / spec_id），版本号回填
    full = {"params": {"very_strong_ratio": -1.0}, "spec_version": 7, "spec_id": "t"}
    r = st.strength_last(synthetic_df, "段", spec=full)
    assert r["state"] == labels[0]
    assert r["spec_version"] == "7"

    # 扁平 params dict；未知键忽略
    r = st.strength_last(synthetic_df, "段",
                         spec={"strong_ratio": -1.0, "very_strong_ratio": 1e9, "foo": 1})
    assert r["state"] == labels[1]

    # 中 / 弱 / 极弱
    r = st.strength_last(synthetic_df, "段",
                         spec={"weak_ratio": -1.0, "strong_ratio": 1e9,
                               "very_strong_ratio": 1e9, "very_weak_ratio": -2.0})
    assert r["state"] == labels[2]
    r = st.strength_last(synthetic_df, "段",
                         spec={"weak_ratio": 1e9, "very_weak_ratio": -1.0,
                               "strong_ratio": 1e9, "very_strong_ratio": 1e9})
    assert r["state"] == labels[3]
    r = st.strength_last(synthetic_df, "段",
                         spec={"weak_ratio": 1e9, "very_weak_ratio": 1e9,
                               "strong_ratio": 1e9, "very_strong_ratio": 1e9})
    assert r["state"] == labels[4]

    # 状态标签本身也可被 spec 覆盖
    r = st.strength_last(synthetic_df, "段",
                         spec={"very_strong_ratio": -1.0,
                               "state_labels": ["A", "B", "C", "D", "E"]})
    assert r["state"] == "A"


def test_strength_spec_flags_controls(synthetic_df):
    # 段偏短：把最小段长阈值放大
    r = st.strength_last(synthetic_df, "段", spec={"min_segment_bars": 100000})
    assert "段偏短" in r["flags"]
    # 整体关闭
    r = st.strength_last(synthetic_df, "段", spec={"flags_enabled": False})
    assert r["flags"] == []
    # 白名单
    r = st.strength_last(synthetic_df, "段",
                         spec={"enabled_flags": ["段偏短"], "min_segment_bars": 100000})
    assert r["flags"] == ["段偏短"]
    # 反向力度占优：把 strong_ratio 压到 -1，只要存在反向前段就应命中
    r = st.strength_last(synthetic_df, "段", spec={"strong_ratio": -1.0})
    if r["ratio_prev_opposite"] is not None:
        assert "反向力度占优" in r["flags"]


def test_strength_no_direction_and_empty(synthetic_df):
    """无方向 / 段不存在：数值全 None、state=『—』、flags 含『无方向』，不抛异常。"""
    # 3 根连最慢的分型均线（MA4）都攒不满，四层都没有方向
    short = synthetic_df.iloc[:3]
    for level in LEVELS:
        r = st.strength_last(short, level)
        assert r["direction"] == 0
        assert r["power"] is None and r["ratio_prev_same"] is None
        assert r["state"] == "—"
        assert "无方向" in r["flags"]

    empty = pd.DataFrame({"close": np.array([], dtype=float)},
                         index=pd.DatetimeIndex([]))
    for level in LEVELS:
        r = st.strength_last(empty, level)
        assert r["direction"] == 0
        assert r["power"] is None
        assert r["segments"] == 0
        assert r["state"] == "—"
        assert "无方向" in r["flags"]

    p = st.strength_profile(short)
    assert p["resonance"] == "含无方向"
    assert p["resonance_dir"] == 0
    assert p["alignment"] == {"with_势": 0}
    assert p["notes"]


def test_strength_single_segment_has_no_ratio():
    """单调上涨只有一段，没有前一同向段：ratio/state 为 None/—，但不报无方向。"""
    n = 800
    close = np.linspace(100.0, 200.0, n)
    df = pd.DataFrame({"close": close}, index=pd.bdate_range("2020-01-01", periods=n))
    for level in LEVELS:
        r = st.strength_last(df, level)
        assert r["direction"] == 1
        assert r["power"] is not None and r["power"] > 0
        assert r["power_prev_same"] is None
        assert r["ratio_prev_same"] is None
        assert r["power_prev_opposite"] is None
        assert r["state"] == "—"
        assert "无方向" not in r["flags"]


def test_strength_ratio_zero_denominator_gives_none():
    """前段 power 为 0（均离差恰为 0）时 ratio 记 None，不做除零。"""
    assert st._ratio_safe(1.0, 0.0) is None
    assert st._ratio_safe(1.0, None) is None
    assert st._ratio_safe(None, 1.0) is None
    assert st._ratio_safe(2.0, 4.0) == 0.5


# ---------------------------------------------------------------------------
# 4.2 四层力度汇总
# ---------------------------------------------------------------------------
def test_strength_profile_structure(synthetic_df):
    p = st.strength_profile(synthetic_df)
    assert set(p) == {"levels", "resonance", "resonance_dir", "alignment",
                      "notes", "spec_version"}
    assert list(p["levels"]) == LEVELS
    for g in LEVELS:
        assert p["levels"][g] == st.strength_last(synthetic_df, g)
        assert set(p["levels"][g]) >= {"level", "direction", "power", "momentum",
                                       "state", "flags", "segments", "spec_version"}
        assert p["levels"][g]["level"] == g
    assert isinstance(p["notes"], list)
    assert p["spec_version"] == st.DEFAULT_SPEC_VERSION

    dirs = [p["levels"][g]["direction"] for g in LEVELS]
    if 0 in dirs:
        assert p["resonance"] == "含无方向"
        assert p["resonance_dir"] == 0
        assert dirs.count(0) == sum(1 for n in p["notes"] if "方向未定" in n)
    elif len(set(dirs)) == 1:
        assert p["resonance"] == "四项同向"
        assert p["resonance_dir"] == dirs[0]
    else:
        assert p["resonance"] == "分歧"
        assert p["resonance_dir"] == 0

    shi_dir = p["levels"]["势"]["direction"]
    want_align = 0 if shi_dir == 0 else sum(1 for d in dirs if d == shi_dir)
    assert p["alignment"] == {"with_势": want_align}
    assert 0 <= want_align <= 4


def test_strength_profile_spec_version(synthetic_df):
    p = st.strength_profile(synthetic_df, spec={"params": {"weak_ratio": 0.1},
                                                "spec_version": 3})
    assert p["spec_version"] == "3"
    assert all(p["levels"][g]["spec_version"] == "3" for g in LEVELS)


def test_strength_profile_empty_frame():
    empty = pd.DataFrame({"close": np.array([], dtype=float)},
                         index=pd.DatetimeIndex([]))
    p = st.strength_profile(empty)
    assert p["resonance"] == "含无方向"
    assert p["resonance_dir"] == 0
    assert p["alignment"] == {"with_势": 0}
    assert len(p["levels"]) == 4
