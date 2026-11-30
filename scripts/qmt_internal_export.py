# coding: utf-8
"""
QMT standard-client internal-Python exporter (no miniQMT / xtquant needed).

How to use:
1. Open Guojin QMT -> "Model Research" / "Strategy Editor" -> new Python strategy.
2. First use QMT "Data Management" to download A-share daily history (2021-01-01 onwards).
3. Paste this file, change SAVE_DIR to an ASCII path, e.g. D:\\qmt_all_a.
4. Run the strategy once. It writes one CSV per stock:
   cn_sh600519.csv, cn_sz000001.csv, ...
5. Give the SAVE_DIR to the TAS scanner:
   python scripts/scan_condition.py --universe <codes.txt> --local-data D:\\qmt_all_a

This strategy only reads data and writes local CSV; it places no orders.
"""
import os
import pandas as pd

SAVE_DIR = r"D:\qmt_all_a"
START_TIME = "20210101"
END_TIME = "20261127"
BATCH = 300  # number of stocks per get_market_data_ex call
SECTORS = ["沪深A股", "北证A股", "沪深京A股"]


def _all_codes(c):
    codes = []
    for sector in SECTORS:
        try:
            items = c.get_stock_list_in_sector(sector)
            if items:
                codes.extend([str(x) for x in items])
        except Exception as exc:
            print("sector failed", sector, exc)
    # keep stocks only, drop indices/ETFs
    out = []
    for code in sorted(set(codes)):
        code = code.upper()
        if code.startswith(("SH.6", "SZ.0", "SZ.3", "BJ.")):
            out.append(code)
    return out


def _to_frame(raw):
    if raw is None:
        return None
    if isinstance(raw, pd.DataFrame):
        df = raw.copy()
    else:
        try:
            df = pd.DataFrame(raw)
        except Exception:
            return None
    if df.empty:
        return None
    if "time" in df.columns:
        dates = pd.to_datetime(df["time"], unit="ms", errors="coerce")
        if dates.isna().all():
            dates = pd.to_datetime(df["time"], errors="coerce")
    else:
        dates = pd.to_datetime(df.index, errors="coerce")
    out = pd.DataFrame({"date": dates})
    for col in ("open", "high", "low", "close", "volume"):
        if col in df.columns:
            out[col] = pd.to_numeric(df[col], errors="coerce")
        elif col == "close" and "close" not in df.columns:
            return None
    if "close" not in out.columns:
        return None
    # close-only data is enough for TAS; synthesize a valid OHLC row
    for col in ("open", "high", "low"):
        if col not in out.columns:
            out[col] = out["close"]
    if "volume" not in out.columns:
        out["volume"] = 0.0
    out = out.dropna(subset=["date", "close"]).sort_values("date")
    return out[["date", "open", "high", "low", "close", "volume"]]


def export_all(c):
    os.makedirs(SAVE_DIR, exist_ok=True)
    codes = _all_codes(c)
    print("total codes", len(codes))
    written = 0
    for start in range(0, len(codes), BATCH):
        batch = codes[start:start + BATCH]
        try:
            data = c.get_market_data_ex(
                [], batch, period="1d", start_time=START_TIME, end_time=END_TIME,
                dividend_type="front", count=-1, subscribe=False, fill_data=True,
            )
        except Exception as exc:
            print("batch failed", start, exc)
            continue
        if not isinstance(data, dict):
            print("unexpected return", type(data))
            continue
        for code, raw in data.items():
            df = _to_frame(raw)
            if df is None or df.empty:
                continue
            symbol = str(code).lower().replace(".", "")
            path = os.path.join(SAVE_DIR, "cn_%s.csv" % symbol)
            df.to_csv(path, index=False, encoding="utf-8-sig")
            written += 1
        print("progress", min(start + BATCH, len(codes)), "/", len(codes), "written", written)
    print("done, written", written, "to", SAVE_DIR)


def init(c):
    try:
        export_all(c)
    except Exception as exc:
        print("export failed", type(exc).__name__, exc)


def handlebar(c):
    pass
