"""对拍与精确有理数的最小回归：三线、方向、离差三路一致。"""
from __future__ import annotations

import numpy as np

from tdx_quant import fenxingbiduanshi as bs
from tdx_quant.audit import exact, ref


def _close(n: int = 300) -> np.ndarray:
    rng = np.random.default_rng(7)
    return np.asarray(100 + np.cumsum(rng.normal(0, 1.5, n)), dtype=float)


def test_ref_matches_direction():
    c = _close()
    for set_ in ("第1组", "第2组", "第3组"):
        for g in bs.GROUP_ORDER:
            p = bs.GROUP_SETS[set_][g]
            if 4 * p > c.size:
                continue
            t = ref.run([float(repr(v)) for v in c.tolist()], p)
            d = bs.direction(*bs.lines(c, g, set_=set_))
            assert d.tolist() == t["D"], (set_, g)


def test_ref_dev_matches():
    c = _close()
    t = ref.run(c.tolist(), 4)
    f, m, s = bs.lines(c, "笔", set_="第1组")
    d = bs.direction(f, m, s)
    dv = bs.dev_series(f, m, s, d)
    assert np.allclose(dv["SUM_DEV"], [np.nan if x is None else x for x in t["SUM_DEV"]],
                       rtol=1e-12, equal_nan=True)


def test_exact_matches_direction():
    c = _close()
    for p in (1, 4, 16):
        q = [float(repr(v)) for v in c.tolist()]
        assert exact.run(q, p) == ref.run(q, p)["D"], p


def test_exact_warmup_has_no_direction():
    """慢线还没值的那几根，真值不能给方向。"""
    c = _close(120)
    d = exact.run(c.tolist(), 8)
    assert d[:31] == [0] * 31
    assert d[31] in (-1, 0, 1)
