"""
全 A 股 + 全指数 日线抓取（新浪源，多线程，断点续传）。

输出：CACHE/*.parquet  单列 close（前复权 / 指数原值）
      CACHE/manifest.json  标的清单与元数据
"""
from __future__ import annotations

import json
import os
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed

warnings.filterwarnings("ignore")

import akshare as ak

CACHE = "/root/.codebuddy/artifact/2f8a7d30-9c21-4f0b-1d67-ef54358b8000/cache_all"
os.makedirs(CACHE, exist_ok=True)
MANIFEST = os.path.join(CACHE, "manifest.json")

START, END = "19900101", "20261112"


def list_stocks():
    df = ak.stock_zh_a_spot()
    out = []
    for code in df["代码"]:
        code = str(code).strip().lower()
        if len(code) != 8:
            continue
        out.append(code)
    return sorted(set(out))


def list_index():
    df = ak.stock_zh_index_spot_sina()
    return sorted(set(str(c).strip().lower() for c in df["代码"] if len(str(c).strip()) == 8))


def fetch(sym: str, kind: str):
    try:
        if kind == "idx":
            df = ak.stock_zh_index_daily(symbol=sym)
        else:
            df = ak.stock_zh_a_daily(symbol=sym, start_date=START, end_date=END, adjust="qfq")
        if df is None or len(df) < 300:
            return sym, kind, 0, "short"
        df = df[["date", "close"]].dropna()
        df = df[df["close"] > 0]
        if len(df) < 300:
            return sym, kind, 0, "short"
        df.to_parquet(os.path.join(CACHE, f"{sym}.parquet"), index=False)
        return sym, kind, len(df), "ok"
    except Exception as e:  # noqa: BLE001
        return sym, kind, 0, f"{type(e).__name__}"


def main():
    t0 = time.time()
    stocks = list_stocks()
    indexs = list_index()
    print(f"清单：个股 {len(stocks)}，指数 {len(indexs)}", flush=True)

    tasks = [(s, "stk") for s in stocks] + [(s, "idx") for s in indexs]
    done = {f[:-8] for f in os.listdir(CACHE) if f.endswith(".parquet")}
    tasks = [t for t in tasks if t[0] not in done]
    print(f"待抓 {len(tasks)}", flush=True)

    res = {}
    fail = []
    n = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch, s, k): (s, k) for s, k in tasks}
        for fu in as_completed(futs):
            sym, kind, bars, st = fu.result()
            n += 1
            if st == "ok":
                res[sym] = dict(kind=kind, bars=bars)
            else:
                fail.append((sym, kind, st))
            if n % 200 == 0:
                print(f"  {n}/{len(tasks)}  ok {len(res)}  fail {len(fail)}  "
                      f"{round(time.time()-t0)}s", flush=True)

    if os.path.exists(MANIFEST):
        old = json.load(open(MANIFEST, encoding="utf-8"))
        res = {**old.get("items", {}), **res}
    json.dump(dict(items=res, fail=fail, ts=time.strftime("%Y-%m-%d %H:%M")),
              open(MANIFEST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"完成：ok {len(res)}  fail {len(fail)}  用时 {round(time.time()-t0)}s")
    if fail:
        from collections import Counter
        print("失败原因：", Counter(f[2] for f in fail).most_common(8))


if __name__ == "__main__":
    main()
