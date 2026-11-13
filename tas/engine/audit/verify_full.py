"""全量验证：逐条核对《分型笔段势-均线组-方向-力度.md》§二 的断言。

对每个行情帧、每组均线（分型/笔/段/势）逐根检验：

  A  8 类情形是否都出现，各类根数
  B  同侧（b、c 同号）却配反向：矛盾数应为 0
  C  分居（b、c 异号）却改向：改动数应为 0
  D  翻转当根是否必为「两线同时同侧」：违例数应为 0
  E  截断审计：截掉后半段重算，末根方向是否不变（无未来函数）
  F  两套独立实现互证：`direction`（逐根循环）vs 向量化锁存，差异应为 0

适配说明：v10 基线 `tdx_quant/audit/verify_full.py` 扫死目录、用多进程；本版把
单帧检验抽成纯函数 `verify_frame`，输入接受 `BarFrame` 或 `DataFrame`（`collect_frames`
还接受可调用回调与带 `fetch_many` 的 DataFeed），命令行用 `--data-dir` / `--demo`。
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from typing import Dict, Iterable, List, Optional, Sequence

import numpy as np
import pandas as pd

from .. import fenxingbiduanshi as bs
from . import check as _check

#: 参与检验的层级顺序。
LEVELS: Sequence[str] = bs.GROUP_ORDER

#: 截断审计的切点（占总根数的比例）。
TRUNC_FRACS: Sequence[float] = (0.25, 0.5, 0.75, 0.95)

#: 累计计数器（数值项，逐帧相加）。
_NUM_KEYS = (
    "n", "live", "same", "apart", "zero",
    "bad_same", "bad_apart", "flips", "bad_flip",
    "trunc_checks", "trunc_bad", "impl_diff",
)


def _frame_df(obj) -> pd.DataFrame:
    """把 DataFrame / BarFrame 统一成 DataFrame。"""
    if isinstance(obj, pd.DataFrame):
        return obj
    frame = getattr(obj, "frame", None)
    if isinstance(frame, pd.DataFrame):
        return frame
    raise TypeError(f"需要 DataFrame 或带 frame 属性的 BarFrame，收到 {type(obj).__name__}")


def _latch(ev: np.ndarray) -> np.ndarray:
    """锁存：ev 为 +1/-1/0，输出「最近一次非零值」。"""
    n = ev.size
    idx = np.where(ev != 0, np.arange(n), -1)
    np.maximum.accumulate(idx, out=idx)
    out = np.zeros(n, dtype=np.int8)
    m = idx >= 0
    out[m] = ev[idx[m]]
    return out


def _level_check(close: np.ndarray, level: str, set_: str, N: float,
                 trunc_fracs: Sequence[float]) -> Dict:
    """单层五项检验。返回该层的计数与 8 类标签分布。"""
    p = bs.GROUP_SETS[set_][level]
    need = int(round(4 * p * N))
    f, m, s = bs.lines(close, level, N, set_)
    live = np.isfinite(f) & np.isfinite(m) & np.isfinite(s)
    sg = bs.signs(f, m, s)
    b, cc = sg["b"], sg["c"]

    # 实现 A：逐根循环
    d = bs.direction(f, m, s).astype(np.int8)
    d[~live] = 0
    # 实现 B：向量化锁存
    d0 = _latch(np.where((b > 0) & (cc > 0), 1,
                         np.where((b < 0) & (cc < 0), -1, 0)).astype(np.int8))

    same = ((b * cc) > 0) & live              # 两线同侧（都不为 0 且同号）
    apart = ((b * cc) < 0) & live             # 两线分居
    # 边界态：至少一条与 S 相等。注意这不等于 perm() 的「重合」，
    # perm() 只要任意两条相等就返回「—」，还包括 F==M。
    zero = ((b == 0) | (cc == 0)) & live

    bad_same = int((same & (d * np.where(b > 0, 1, -1) < 0)).sum())
    prev = np.concatenate(([0], d[:-1]))
    bad_apart = int((apart & (d != prev)).sum())
    flips = np.where(np.diff(d) != 0)[0] + 1
    bad_flip = int((~same[flips]).sum()) if flips.size else 0
    impl_diff = int((d != d0).sum())

    # 8 类标签分布（只统计方向已定且三线齐的根；应恰为 8 类）
    counter: Counter = Counter()
    for i in np.where((d != 0) & live)[0]:
        counter[bs.state_name(float(f[i]), float(m[i]), float(s[i]), int(d[i]))] += 1

    # 截断审计：4 个切点，末根方向必须与全量一致（无未来函数）
    trunc_checks = trunc_bad = 0
    for fr in trunc_fracs:
        t = int(close.size * fr)
        if t < need + 5:
            continue
        sub = close[: t + 1]
        f2, m2, s2 = bs.lines(sub, level, N, set_)
        d2 = bs.direction(f2, m2, s2)
        trunc_checks += 1
        trunc_bad += int(d2[-1] != d[t])

    return {
        "n": int(close.size),
        "live": int(live.sum()),
        "same": int(same.sum()),
        "apart": int(apart.sum()),
        "zero": int(zero.sum()),
        "bad_same": bad_same,
        "bad_apart": bad_apart,
        "flips": int(flips.size),
        "bad_flip": bad_flip,
        "trunc_checks": trunc_checks,
        "trunc_bad": trunc_bad,
        "impl_diff": impl_diff,
        "states": {k: int(v) for k, v in sorted(counter.items())},
    }


def verify_frame(frame, set_: str = "第1组", N: float = 1.0,
                 levels: Optional[Sequence[str]] = None,
                 trunc_fracs: Sequence[float] = TRUNC_FRACS) -> Dict[str, Dict]:
    """单帧五项检验，返回 ``{层级: 计数}``。

    `frame` 可以是 `pandas.DataFrame`（需含 close 列）或契约层 `BarFrame`。
    """
    df = _frame_df(frame)
    close = np.asarray(df["close"].to_numpy(dtype=float), dtype=float)
    out: Dict[str, Dict] = {}
    for level in (levels or LEVELS):
        out[level] = _level_check(close, level, set_, N, trunc_fracs)
    return out


def _merge_into(agg: Dict[str, Dict], part: Dict[str, Dict]) -> None:
    for level, v in part.items():
        cur = agg.setdefault(level, {k: 0 for k in _NUM_KEYS})
        cur.setdefault("states", {})
        for k in _NUM_KEYS:
            cur[k] += int(v[k])
        for lab, cnt in v.get("states", {}).items():
            cur["states"][lab] = cur["states"].get(lab, 0) + int(cnt)


def verify_many(frames: Iterable, set_: str = "第1组", N: float = 1.0,
                levels: Optional[Sequence[str]] = None,
                trunc_fracs: Sequence[float] = TRUNC_FRACS) -> Dict[str, Dict]:
    """多帧累计检验结果；`frames` 可为 DataFrame / BarFrame 的可迭代对象。"""
    agg: Dict[str, Dict] = {}
    for fr in frames:
        if fr is None:
            continue
        _merge_into(agg, verify_frame(fr, set_, N, levels, trunc_fracs))
    return agg


def collect_frames(source, instruments: Optional[Sequence] = None) -> List:
    """把数据来源统一成帧列表。

    支持：帧的可迭代对象、无参可调用回调、带 ``fetch_many`` 的 DataFeed
    （此时需同时提供 ``instruments``）。
    """
    fetch_many = getattr(source, "fetch_many", None)
    if callable(fetch_many):
        if instruments is None:
            raise ValueError("DataFeed 来源需要同时提供 instruments 列表")
        got = fetch_many(instruments)
        return [v for v in got.values() if not isinstance(v, BaseException)]
    if callable(source):
        source = source()
    if isinstance(source, pd.DataFrame) or hasattr(source, "frame"):
        return [source]
    return [x for x in source if x is not None]


def _print_summary(agg: Dict[str, Dict]) -> None:
    print(f"\n{'项':4s}{'根数':>10s}{'同侧':>10s}{'分居':>10s}{'重合':>9s}"
          f"{'同侧反向':>9s}{'分居被改':>9s}{'翻转':>9s}{'翻转非同时':>10s}"
          f"{'截断不一致':>10s}{'两套差':>8s}{'8类':>4s}")
    for g in LEVELS:
        v = agg.get(g)
        if not v:
            continue
        n_cls = len([k for k in v.get("states", {}) if not k.startswith("—")])
        print(f"{g:4s}{v['n']:>10,}{v['same']:>10,}{v['apart']:>10,}{v['zero']:>9,}"
              f"{v['bad_same']:>9,}{v['bad_apart']:>9,}{v['flips']:>9,}"
              f"{v['bad_flip']:>10,}{v['trunc_bad']:>10,}{v['impl_diff']:>8,}{n_cls:>4d}")


def _bad_total(agg: Dict[str, Dict]) -> int:
    bad = 0
    for v in agg.values():
        bad += v["bad_same"] + v["bad_apart"] + v["bad_flip"]
        bad += v["trunc_bad"] + v["impl_diff"]
    return bad


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tas.engine.audit.verify_full")
    ap.add_argument("--data-dir", default="", help="行情目录（*.parquet / *.csv，需含 close 列）")
    ap.add_argument("--demo", action="store_true", help="不读文件，用确定性合成序列自检")
    ap.add_argument("--set", default="第1组", choices=check_sets(), help="均线组")
    ap.add_argument("--n", type=int, default=0, help="抽样标的数，0 为全部")
    a = ap.parse_args(argv)

    frames: List = []
    if a.demo:
        close = _check._demo_close(1500)
        frames = [pd.DataFrame({"close": close})]
        print("demo：1 个合成标的", flush=True)
    elif a.data_dir:
        fs = _check._files(a.data_dir, a.n)
        for fp in fs:
            c = _check._close_from_file(fp)
            if c is not None:
                frames.append(pd.DataFrame({"close": c}))
        print(f"标的 {len(frames)}", flush=True)
    else:
        print("需要 --data-dir 或 --demo", file=sys.stderr)
        return 2

    agg = verify_many(frames, set_=a.set)
    _print_summary(agg)
    bad = _bad_total(agg)
    classes = set()
    for v in agg.values():
        classes.update(k for k in v.get("states", {}) if not k.startswith("—"))
    print(f"\n8 类覆盖：{len(classes)}/8   五项检验差异合计：{bad}")
    return 0 if bad == 0 else 1


def check_sets() -> List[str]:
    """argparse 的 choices：三组均线组名。"""
    return list(bs.GROUP_SETS)


if __name__ == "__main__":
    sys.exit(main())
