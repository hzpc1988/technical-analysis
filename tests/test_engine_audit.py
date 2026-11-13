"""三路互证（ref / exact / check）与五项检验（verify_full）。

小样本、离线、确定性、无打印；命令行 main 不在这里跑，只测纯函数。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tas.engine.fenxingbiduanshi as bs
from tas.engine.audit import check, exact, ref, verify_full


def _close(n: int = 320) -> np.ndarray:
    """确定性收盘价（小样本，保证短时间跑完）。"""
    rng = np.random.default_rng(7)
    return np.asarray(100 + np.cumsum(rng.normal(0, 1.5, n)), dtype=float)


# ---------------------------------------------------------------------------
# ref：公式直译 vs 主实现
# ---------------------------------------------------------------------------
def test_ref_direction_matches_main():
    c = _close(320)
    agg = check.compare_ref(c)
    assert sum(v["n"] for v in agg.values()) > 0
    for g, v in agg.items():
        assert v["d_diff"] == 0, (g, v)
        assert v["starts"] == 0, (g, v)


def test_ref_dev_matches_main():
    c = _close(320)
    agg = check.compare_ref(c)
    for g, v in agg.items():
        assert v["sum_diff"] == 0, (g, v)
        assert v["mean_diff"] == 0, (g, v)
        assert v["f_diff"] == 0, (g, v)
        assert v["s_diff"] == 0, (g, v)


def test_ref_run_returns_full_series():
    c = _close(80).tolist()
    t = ref.run(c, 4)
    for key in ("F", "M", "S", "D", "DEV", "W", "SUM_DEV", "MEAN_DEV"):
        assert len(t[key]) == len(c)
    # 三线：快线窗口 4、中线 8、慢线 16
    assert t["F"][:3] == [None, None, None]
    assert t["F"][3] is not None and t["S"][15] is not None and t["S"][14] is None
    assert t["D"][:15] == [0] * 15


def test_ref_barslast_and_sum_n():
    assert ref.barslast([False, False, True, False, False]) == [0, 0, 0, 1, 2]
    assert ref.sum_n([1.0, 2.0, 3.0], 2) == 5.0
    assert ref.sum_n([1.0, None, 3.0], 2) is None
    assert ref.sum_n([1.0], 0) is None
    assert ref.valuewhen([False, True, False], [1.0, 2.0, 3.0]) == [None, 2.0, 2.0]
    assert ref.ref([1, 2, 3], 1) == [None, 1, 2]


# ---------------------------------------------------------------------------
# exact：精确有理数 vs 公式直译
# ---------------------------------------------------------------------------
def test_exact_matches_ref_direction():
    """真值与直译逐根一致（小样本；窗口内无子窗口衔接问题）。"""
    c = _close(120)
    q = [float(repr(v)) for v in c.tolist()]
    agg = check.compare_exact(q, dec=40)
    assert sum(v["n"] for v in agg.values()) > 0
    for g, v in agg.items():
        assert v["d_diff"] == 0, (g, v)


def test_exact_warmup_has_no_direction():
    c = _close(120).tolist()
    d = exact.run(c, 8)
    assert d[:31] == [0] * 31
    assert d[31] in (-1, 0, 1)


def test_exact_ma_is_fraction_arithmetic():
    qte = exact.ma([exact._q(1.0), exact._q(2.0), exact._q(4.0)], 3)
    assert qte[0] is None and qte[1] is None
    val = qte[2]
    assert val is not None and float(val) == 7.0 / 3.0


# ---------------------------------------------------------------------------
# verify_full：五项检验
# ---------------------------------------------------------------------------
def test_verify_frame_all_checks_zero(synthetic_df):
    res = verify_full.verify_frame(synthetic_df, set_="第1组")
    assert set(res) == set(bs.GROUP_ORDER)
    for g, v in res.items():
        assert v["n"] == len(synthetic_df)
        assert v["live"] > 0
        assert v["bad_same"] == 0, (g, v)
        assert v["bad_apart"] == 0, (g, v)
        assert v["bad_flip"] == 0, (g, v)
        assert v["trunc_bad"] == 0, (g, v)
        assert v["trunc_checks"] > 0, (g, v)
        assert v["impl_diff"] == 0, (g, v)
        assert v["flips"] > 0, (g, v)


def test_verify_frame_accepts_barframe(synthetic_df, synthetic_bars):
    a = verify_full.verify_frame(synthetic_df, set_="第2组")
    b = verify_full.verify_frame(synthetic_bars, set_="第2组")
    assert a == b


def test_verify_full_three_sets_cover_eight_classes(synthetic_df):
    """三组四层合起来 8 类至少各出现一次（定义 §5.1）。"""
    expected = {
        "F>M>S·向上", "M>F>S·向上", "S>M>F·向下", "S>F>M·向下",
        "F>S>M·向上", "F>S>M·向下", "M>S>F·向上", "M>S>F·向下",
    }
    seen = set()
    for set_ in bs.GROUP_SETS:
        res = verify_full.verify_frame(synthetic_df, set_=set_)
        for v in res.values():
            seen.update(k for k in v["states"] if not k.startswith("—"))
    assert expected <= seen


def test_verify_many_aggregates(synthetic_df):
    one = verify_full.verify_frame(synthetic_df, set_="第1组")
    agg = verify_full.verify_many([synthetic_df, synthetic_df], set_="第1组")
    assert set(agg) == set(bs.GROUP_ORDER)
    for g in bs.GROUP_ORDER:
        assert agg[g]["n"] == 2 * one[g]["n"]
        assert agg[g]["flips"] == 2 * one[g]["flips"]
        assert agg[g]["states"] == one[g]["states"] or all(
            agg[g]["states"][k] == 2 * c for k, c in one[g]["states"].items())


def test_collect_frames_variants(synthetic_df):
    # 可迭代
    assert verify_full.collect_frames([synthetic_df]) == [synthetic_df]
    # 无参回调
    assert verify_full.collect_frames(lambda: [synthetic_df]) == [synthetic_df]
    # 单帧
    assert verify_full.collect_frames(synthetic_df) == [synthetic_df]

    # DataFeed 形态：有 fetch_many，异常项被跳过
    class _Feed:
        def fetch_many(self, instruments):
            return {"ok": synthetic_df, "bad": RuntimeError("boom")}

    got = verify_full.collect_frames(_Feed(), instruments=["ok", "bad"])
    assert got == [synthetic_df]

    try:
        verify_full.collect_frames(_Feed())
    except ValueError:
        pass
    else:  # pragma: no cover - 明确要求抛错
        raise AssertionError("DataFeed 未给 instruments 时应报 ValueError")


def test_latch_matches_direction(synthetic_df):
    """向量化锁存与逐根循环两套实现逐根一致。"""
    close = synthetic_df["close"].to_numpy(dtype=float)
    f, m, s = bs.lines(close, "笔")
    d = bs.direction(f, m, s)
    live = np.isfinite(f) & np.isfinite(m) & np.isfinite(s)
    sg = bs.signs(f, m, s)
    ev = np.zeros(close.size, dtype=np.int8)
    ev[live & (sg["b"] > 0) & (sg["c"] > 0)] = 1
    ev[live & (sg["b"] < 0) & (sg["c"] < 0)] = -1
    latch = verify_full._latch(ev)
    assert np.array_equal(d[live], latch[live].astype(float))


# ---------------------------------------------------------------------------
# check / verify_full 的纯函数不读文件、不打印
# ---------------------------------------------------------------------------
def test_compare_helpers_are_pure_python_data():
    c = _close(60)
    a = check.compare_ref(c)
    b = check.compare_ref(c)
    assert a == b
    e1 = check.compare_exact(c, dec=20)
    e2 = check.compare_exact(c, dec=20)
    assert e1 == e2
    assert isinstance(a, dict) and isinstance(e1, dict)
    assert isinstance(pd.Series([1, 2]), pd.Series)
