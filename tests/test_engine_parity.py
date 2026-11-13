"""与 v10 基线（`vendor/tdx_quant/`）逐字段对拍：差异必须为 0。

覆盖第 1/2/3 组 × 分型/笔/段/势：
- 三线 F/M/S、符号 b/c/a；
- `direction` / `direction_bar` 逐根；
- `DEV` / `SUM_DEV` / `MEAN_DEV` / `WINDOW` 逐根；
- `class_series` 标签逐根、`segments` 每个字段；
- `analyze` 的每个字段（含 momentum / valid / 文本字段）。

所有比较都用严格相等（NaN 视为相等），不做容差——移植要求「零差异」。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import numpy as np
import pytest

import tas.engine.fenxingbiduanshi as bs

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor"

SETS = ["第1组", "第2组", "第3组"]
GROUPS = list(bs.GROUP_ORDER)


@pytest.fixture(scope="module")
def vendor():
    """按文件路径加载 vendor 里的基线包（包名不与 tas 冲突）。"""
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))
    return importlib.import_module("tdx_quant.fenxingbiduanshi")


def _same_array(a, b, label: str) -> None:
    a = np.asarray(a)
    b = np.asarray(b)
    assert a.shape == b.shape, f"{label} 形状不同：{a.shape} vs {b.shape}"
    assert np.array_equal(a, b, equal_nan=True), f"{label} 有差异"


@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_lines_parity(vendor, synthetic_df, set_, group):
    close = synthetic_df["close"].to_numpy(dtype=float)
    vf, vm, vs = vendor.lines(close, group, N=1.0, set_=set_)
    f, m, s = bs.lines(close, group, N=1.0, set_=set_)
    _same_array(f, vf, f"{set_}/{group} F")
    _same_array(m, vm, f"{set_}/{group} M")
    _same_array(s, vs, f"{set_}/{group} S")


@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_signs_parity(vendor, synthetic_df, set_, group):
    close = synthetic_df["close"].to_numpy(dtype=float)
    vf, vm, vs = vendor.lines(close, group, N=1.0, set_=set_)
    f, m, s = bs.lines(close, group, N=1.0, set_=set_)
    vsg = vendor.signs(vf, vm, vs)
    sg = bs.signs(f, m, s)
    assert set(vsg) == set(sg) == {"a", "b", "c"}
    for key in ("a", "b", "c"):
        _same_array(sg[key], vsg[key], f"{set_}/{group} signs[{key}]")


@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_direction_parity(vendor, synthetic_df, set_, group):
    close = synthetic_df["close"].to_numpy(dtype=float)
    vf, vm, vs = vendor.lines(close, group, N=1.0, set_=set_)
    f, m, s = bs.lines(close, group, N=1.0, set_=set_)
    vd = vendor.direction(vf, vm, vs)
    d = bs.direction(f, m, s)
    _same_array(d, vd, f"{set_}/{group} direction")
    _same_array(bs.direction_bar(f, m, s), vendor.direction_bar(vf, vm, vs),
                f"{set_}/{group} direction_bar")


@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_dev_parity(vendor, synthetic_df, set_, group):
    close = synthetic_df["close"].to_numpy(dtype=float)
    vf, vm, vs = vendor.lines(close, group, N=1.0, set_=set_)
    f, m, s = bs.lines(close, group, N=1.0, set_=set_)
    vd = vendor.direction(vf, vm, vs)
    d = bs.direction(f, m, s)
    vdv = vendor.dev_series(vf, vm, vs, vd)
    dv = bs.dev_series(f, m, s, d)
    assert set(vdv) == set(dv) == {"DEV", "SUM_DEV", "MEAN_DEV", "WINDOW"}
    for key in ("DEV", "SUM_DEV", "MEAN_DEV", "WINDOW"):
        _same_array(dv[key], vdv[key], f"{set_}/{group} {key}")


@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_class_series_parity(vendor, synthetic_df, set_, group):
    close = synthetic_df["close"].to_numpy(dtype=float)
    vlab = vendor.class_series(close, group, N=1.0, set_=set_)
    lab = bs.class_series(close, group, N=1.0, set_=set_)
    assert len(lab) == len(vlab)
    assert list(lab) == list(vlab), f"{set_}/{group} 8 类标签有差异"


@pytest.mark.parametrize("set_", SETS)
@pytest.mark.parametrize("group", GROUPS)
def test_segments_parity(vendor, synthetic_df, set_, group):
    close = synthetic_df["close"].to_numpy(dtype=float)
    vseg = vendor.segments(close, group, N=1.0, set_=set_)
    seg = bs.segments(close, group, N=1.0, set_=set_)
    assert list(seg.columns) == list(vseg.columns)
    assert len(seg) == len(vseg)
    for col in ("start", "end", "bars", "label"):
        assert list(seg[col]) == list(vseg[col]), f"{set_}/{group} segments.{col} 有差异"
    _same_array(seg["change"].to_numpy(dtype=float),
                vseg["change"].to_numpy(dtype=float),
                f"{set_}/{group} segments.change")


@pytest.mark.parametrize("set_", SETS)
def test_analyze_parity(vendor, synthetic_df, set_):
    va = vendor.analyze(synthetic_df, N=1.0, set_=set_)
    a = bs.analyze(synthetic_df, N=1.0, set_=set_)
    assert set(a) == set(va) == set(bs.GROUP_ORDER)
    for g in bs.GROUP_ORDER:
        da = a[g].as_dict()
        dv = va[g].as_dict()
        assert set(da) == set(dv), f"{set_}/{g} 字段集合不同"
        for key in da:
            if isinstance(da[key], float):
                _same_array(np.array([da[key]]), np.array([dv[key]]),
                            f"{set_}/{g}.{key}")
            else:
                assert da[key] == dv[key], f"{set_}/{g}.{key} 有差异"
    assert bs.resonance(a) == vendor.resonance(va)


@pytest.mark.parametrize("set_", SETS)
def test_level_readings_parity(vendor, synthetic_df, set_):
    """新增的 level_readings 与基线 analyze 逐字段一致。"""
    va = vendor.analyze(synthetic_df, N=1.0, set_=set_)
    lr = bs.level_readings(synthetic_df, N=1.0, set_=set_)
    for g in bs.GROUP_ORDER:
        assert lr[g].as_dict() == va[g].as_dict()
