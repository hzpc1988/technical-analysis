"""
全量验证：逐条核对《分型笔段势-均线组-方向-力度.md》§二 的断言。用 TDXQ_SET 选第 1/2/3 组。

数据：cache_all 下 5,555 个标的（全部 A 股 + 全部指数）。
对每个标的、每组（笔/段/势）逐根检验：

  A  8 类情形是否都出现，各类根数与占比
  B  同侧（b、c 同号）却配反向：矛盾数应为 0
  C  分居（b、c 异号）却改向：改动数应为 0
  D  翻转当根是否必为「两线同时同侧」：违例数应为 0
  E  截断审计：截掉后半段重算，末根方向是否不变（无未来函数）
  F  两套独立实现互证：fenxingbiduanshi.direction（逐根循环）vs latch（向量化），差异应为 0
"""
from __future__ import annotations

import glob
import json
import os
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from tdx_quant import fenxingbiduanshi as dd

CACHE = "/root/.codebuddy/artifact/2f8a7d30-9c21-4f0b-1d67-ef54358b8000/cache_all"

# 被验的组：定义 §一 的哪一组，默认第 1 组（分型笔段势 1-4-16-64）
SET_NAME = os.environ.get("TDXQ_SET", "第1组")
SPEC = dd.GROUP_SETS[SET_NAME]
OUT = "/root/.codebuddy/artifact/2f8a7d30-9c21-4f0b-1d67-ef54358b8000/verify_full.json"
OUT = OUT.replace(".json", f"_{SET_NAME}.json")
MIN_BARS = 300


def sgn(x, base):
    """符号，带与主实现相同的相对容差（见定义 §三 判等容差）。

    不加会与主实现不同口径：数学上相等的均线在浮点上落到两侧时，
    这里的 b/c 与 direction() 里的不一致，会误报「同侧却配反向」。
    """
    eps = dd.REL_EPS * np.maximum(np.abs(base), 1e-12)
    out = np.zeros_like(x, dtype=np.int8)
    out[x > eps] = 1
    out[x < -eps] = -1
    return out


def latch(ev):
    """锁存：ev 为 +1/-1/0，输出「最近一次非零值」。"""
    n = ev.size
    idx = np.where(ev != 0, np.arange(n), -1)
    np.maximum.accumulate(idx, out=idx)
    out = np.zeros(n, dtype=np.int8)
    m = idx >= 0
    out[m] = ev[idx[m]]
    return out


def one(fp):
    try:
        c = pd.read_parquet(fp)["close"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001
        return None
    if c.size < MIN_BARS or not np.isfinite(c).all() or (c <= 0).any():
        return None

    res = {}
    for g, p in SPEC.items():
        f, m, s = dd.ma(c, p), dd.ma(c, 2 * p), dd.ma(c, 4 * p)
        b = sgn(f - s, s)
        cc = sgn(m - s, s)
        d = dd.direction(f, m, s).astype(np.int8)   # 实现 A：逐根循环
        d[~np.isfinite(f)] = 0                      # 开头缺线的根不计方向

        # 实现 B：向量化锁存
        d0 = latch(np.where((b > 0) & (cc > 0), 1,
                            np.where((b < 0) & (cc < 0), -1, 0)).astype(np.int8))

        n = c.size
        live = np.isfinite(f) & np.isfinite(m) & np.isfinite(s)
        same = ((b * cc) > 0) & live              # 两线同侧（都不为 0 且同号）
        apart = ((b * cc) < 0) & live             # 两线分居
        # 边界态：至少一条与 S 相等。注意这不等于 perm() 的「重合」，
        # perm() 只要任意两条相等就返回「—」，还包括 F==M。
        zero = ((b == 0) | (cc == 0)) & live

        # A：8 类计数。code 只由 (b, c) 决定：-1/0/+1 → 0..8
        code = (b.astype(np.int32) + 1) * 3 + (cc.astype(np.int32) + 1)
        cnt = Counter(zip(code[live].tolist(), d[live].tolist()))

        # B：同侧但方向反向
        bad_same = int((same & (d * np.where(b > 0, 1, -1) < 0)).sum())
        # C：分居时方向被改动
        prev = np.concatenate(([0], d[:-1]))
        bad_apart = int((apart & (d != prev)).sum())
        # D：翻转当根非同时同侧
        flips = np.where(np.diff(d) != 0)[0] + 1
        bad_flip = int((~same[flips]).sum()) if flips.size else 0
        # F：两套实现互证
        tdx_diff = int((d != d0).sum())
        res[g] = dict(
            n=n, live=int(live.sum()), same=int(same.sum()), apart=int(apart.sum()), zero=int(zero.sum()),
            bad_same=bad_same, bad_apart=bad_apart, flips=int(flips.size),
            bad_flip=bad_flip, tdx_diff=tdx_diff,
            cnt=dict(cnt),
        )
    return res


def trunc(fp):
    """截断审计：4 个切点，末根方向必须与全量一致。"""
    try:
        c = pd.read_parquet(fp)["close"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001
        return None
    if c.size < MIN_BARS:
        return None
    out = {}
    for g, p in SPEC.items():
        f, m, s = dd.ma(c, p), dd.ma(c, 2 * p), dd.ma(c, 4 * p)
        d = dd.direction(f, m, s)
        ok = bad = 0
        for fr in (0.25, 0.5, 0.75, 0.95):
            t = int(c.size * fr)
            if t < 4 * p + 5:
                continue
            sub = c[: t + 1]
            d2 = dd.direction(dd.ma(sub, p), dd.ma(sub, 2 * p), dd.ma(sub, 4 * p))
            ok += 1
            bad += int(d2[-1] != d[t])
        out[g] = (ok, bad)
    return out


def main():
    t0 = time.time()
    files = sorted(glob.glob(f"{CACHE}/*.parquet"))
    print(f"标的 {len(files)}", flush=True)

    rows = {g: dict(n=0, same=0, apart=0, zero=0, bad_same=0, bad_apart=0,
                    flips=0, bad_flip=0, tdx_diff=0) for g in SPEC}
    cnt = {g: Counter() for g in SPEC}

    with ProcessPoolExecutor(max_workers=8) as ex:
        for k, r in enumerate(ex.map(one, files, chunksize=20)):
            if r:
                for g, v in r.items():
                    for key in rows[g]:
                        rows[g][key] += v[key]
                    cnt[g].update(v["cnt"])
            if (k + 1) % 1000 == 0:
                print(f"  {k+1}/{len(files)}  {round(time.time()-t0)}s", flush=True)

    print(f"\n=== 截断审计（{SET_NAME}） ===", flush=True)
    tr = {g: [0, 0] for g in SPEC}
    sample = files
    with ProcessPoolExecutor(max_workers=8) as ex:
        for k, r in enumerate(ex.map(trunc, sample, chunksize=10)):
            if r:
                for g, (ok, bad) in r.items():
                    tr[g][0] += ok
                    tr[g][1] += bad

    out = {}
    for g in SPEC:
        v = rows[g]
        v["trunc_checks"], v["trunc_bad"] = tr[g]
        v["states"] = {f"{c}_{dr}": n for (c, dr), n in sorted(cnt[g].items())}
        out[g] = v
        print(f"\n【{g}】根数 {v['n']:,}  同侧 {v['same']:,}  分居 {v['apart']:,}  重合 {v['zero']:,}")
        print(f"  同侧反向 {v['bad_same']}  分居被改 {v['bad_apart']}  翻转 {v['flips']:,}  翻转非同侧 {v['bad_flip']}")
        print(f"  截断 {v['trunc_checks']:,} 次  不一致 {v['trunc_bad']}  两套实现差异 {v['tdx_diff']:,}")

    json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1, default=int)
    print(f"\n用时 {round(time.time()-t0)}s → {OUT}")


if __name__ == "__main__":
    main()
