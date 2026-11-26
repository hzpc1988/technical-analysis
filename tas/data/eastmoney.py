"""东方财富行情供应方 + 全 A 股票列表（纯标准库 urllib，无需 token）。

定位：与腾讯互补。

- 腾讯：单次约 800 根，速度快，适合单只/小批量；
- 东方财富：日线可回溯到上市附近（实测 2018 年以来 2,000+ 根），一次请求可取长历史，
  适合第3组势（需 1024N 根）和全 A 批量落盘。

注意：两者都是公开非官方接口，没有 SLA；同一策略必须固定同一数据源/复权口径。
本模块只取数，不做选股判断。
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

import pandas as pd

from ..contracts import (
    BAR_COLUMNS,
    BarFrame,
    Capability,
    DataError,
    Instrument,
    InstrumentKind,
    Market,
)
from .clean import clean_ohlc
from .normalize import as_date_str, normalize_adjust

EASTMONEY_KLINE_ENDPOINT = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EASTMONEY_LIST_ENDPOINT = "https://push2.eastmoney.com/api/qt/clist/get"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
_DEFAULT_TIMEOUT = 20.0
_DEFAULT_RETRIES = 2
_FQT = {"qfq": "1", "hfq": "2", "none": "0"}


def _today() -> str:
    return date.today().isoformat()


def _http_get_json(url: str, *, timeout: float, retries: int) -> Dict[str, Any]:
    """带重试的 JSON GET；失败统一转 DataError（中文）。"""
    last_error: Optional[Exception] = None
    for attempt in range(max(1, int(retries)) + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
            raw = urllib.request.urlopen(request, timeout=timeout).read()
            data = json.loads(raw.decode("utf-8", "replace"))
            if not isinstance(data, dict):
                raise ValueError("响应不是 JSON 对象")
            return data
        except Exception as exc:  # noqa: BLE001 - 网络错误统一降级
            last_error = exc
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise DataError(f"东方财富请求失败（{url.split('?', 1)[0]}）：{type(last_error).__name__}: {last_error}")


def eastmoney_secid(instrument: Instrument) -> str:
    """A 股代码 → 东财 secid；沪市 1.xxxxxx，深/北 0.xxxxxx。"""
    if instrument.market is not Market.CN:
        raise DataError(f"东方财富供应方 v1 只支持 A 股，收到 {instrument.key}")
    symbol = instrument.symbol.lower()
    code = symbol[2:] if symbol[:2] in {"sh", "sz", "bj"} else symbol
    if not code.isdigit() or len(code) != 6:
        raise DataError(f"东方财富需要 6 位 A 股代码，收到 {instrument.symbol}")
    prefix = "1" if symbol.startswith("sh") else "0"
    return f"{prefix}.{code}"


def parse_kline(payload: Dict[str, Any], instrument: Instrument) -> pd.DataFrame:
    """解析东方财富 kline JSON → 标准 OHLCV DataFrame。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    klines = data.get("klines") if isinstance(data, dict) else None
    if not isinstance(klines, list):
        raise DataError(f"东方财富 K 线响应缺少 data.klines：{instrument.display}")
    records: List[Dict[str, Any]] = []
    for line in klines:
        parts = str(line).split(",")
        if len(parts) < 6:
            continue
        records.append({
            "date": parts[0],
            "open": parts[1],
            "close": parts[2],
            "high": parts[3],
            "low": parts[4],
            "volume": parts[5],
        })
    if not records:
        raise DataError(f"东方财富 K 线为空：{instrument.display}")
    frame = pd.DataFrame(records)
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame = frame.dropna(subset=["date"])
    if frame.empty:
        raise DataError(f"东方财富 K 线日期全部无法解析：{instrument.display}")
    for column in ("open", "high", "low", "close", "volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype(float)
    frame = frame.set_index("date").sort_index()
    frame.index.name = "date"
    return frame[list(BAR_COLUMNS) + ["volume"]]


def parse_a_share_list(payload: Dict[str, Any]) -> List[Instrument]:
    """解析东财 clist JSON → A 股 Instrument 列表。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    rows = data.get("diff") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise DataError("东方财富 A 股列表响应缺少 data.diff")
    out: List[Instrument] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("f12") or "").strip()
        name = str(row.get("f14") or "").strip()
        market_id = str(row.get("f13") or "")
        if not code or not code.isdigit() or len(code) != 6:
            continue
        prefix = "sh" if market_id == "1" else "sz"
        if "退" in name or name.upper().startswith("PT"):
            continue  # 排除已退市/PT 代码，避免全A扫描产生无意义失败
        out.append(Instrument(f"{prefix}{code}", Market.CN, InstrumentKind.STOCK, name or code))
    return out


class EastmoneyBarProvider:
    """东方财富日线供应方（A 股个股/ETF/指数），支持长历史与全 A 列表。"""

    provider_id = "eastmoney"
    capability = Capability.BARS
    priority = 15  # 比腾讯(20)优先，用于长历史；DataFeed 默认不注册，按需显式开启

    def __init__(self, timeout: float = _DEFAULT_TIMEOUT, retries: int = _DEFAULT_RETRIES) -> None:
        self.timeout = float(timeout)
        self.retries = int(retries)

    def supports(self, instrument: Instrument) -> bool:
        try:
            eastmoney_secid(instrument)
            return True
        except (DataError, TypeError, AttributeError):
            return False

    def describe(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "capability": self.capability.value,
            "priority": self.priority,
            "display_name": "东方财富日线（纯标准库 urllib）",
            "markets": ["cn"],
            "kinds": ["stock", "etf", "index"],
            "adjust": ["qfq", "hfq", "none"],
            "endpoint": EASTMONEY_KLINE_ENDPOINT,
            "max_bars_per_request": "长历史（受接口返回上限，实测 2018 年以来 2,000+ 根）",
            "timeout_s": self.timeout,
            "retries": self.retries,
            "note": "公开非官方接口；全 A 列表见 fetch_cn_a_share_list()",
        }

    def fetch_bars(
        self,
        instrument: Instrument,
        start: str = "2018-01-01",
        end: Optional[str] = None,
        adjust: str = "qfq",
        as_of: Optional[str] = None,
    ) -> BarFrame:
        secid = eastmoney_secid(instrument)
        adj = normalize_adjust(adjust)
        start_s = as_date_str(start, default="2018-01-01", field="start")
        end_s = as_date_str(end, default=_today(), field="end")
        as_of_s = as_date_str(as_of, default=end_s, field="as_of")
        if end_s > as_of_s:
            end_s = as_of_s
        if start_s > end_s:
            raise DataError(f"起始日 {start_s} 晚于截止日 {end_s}（{instrument.display}）")
        fqt = _FQT.get(adj)
        if fqt is None:
            raise DataError(f"东方财富不支持复权口径：{adjust!r}")
        params = {
            "secid": secid,
            "klt": "101",
            "fqt": fqt,
            "beg": start_s.replace("-", ""),
            "end": end_s.replace("-", ""),
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        }
        url = f"{EASTMONEY_KLINE_ENDPOINT}?{urllib.parse.urlencode(params)}"
        payload = _http_get_json(url, timeout=self.timeout, retries=self.retries)
        parsed = parse_kline(payload, instrument)
        frame, report = clean_ohlc(parsed, adjust=adj)
        frame = frame[(frame.index >= pd.Timestamp(start_s)) & (frame.index <= pd.Timestamp(as_of_s))]
        if frame.empty:
            raise DataError(f"东方财富返回空窗口：{instrument.display}（{start_s}~{as_of_s}）")
        meta = {
            "provider": self.provider_id,
            "code": secid,
            "endpoint": url,
            "request": {
                "start": start_s, "end": end_s, "as_of": as_of_s,
                "adjust": adj, "fqt": fqt,
            },
            "rows_raw": int(len(parsed)),
            "rows": int(len(frame)),
            "clean_report": report.as_dict(),
        }
        return BarFrame(
            instrument=instrument, frame=frame, source=self.provider_id,
            adjust=adj, as_of=as_of_s, meta=meta,
        )


def fetch_cn_a_share_list(*, timeout: float = _DEFAULT_TIMEOUT, retries: int = _DEFAULT_RETRIES,
                           page_size: int = 100, max_pages: int = 80) -> List[Instrument]:
    """拉取全 A 股列表（沪深主板/创业板/科创板，东财 clist）。"""
    out: List[Instrument] = []
    seen: set[str] = set()
    total = None
    for page in range(1, max_pages + 1):
        params = {
            "pn": str(page), "pz": str(page_size), "po": "0", "np": "1",
            "fltt": "2", "invt": "2", "fid": "f12",
            "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
            "fields": "f12,f13,f14",
        }
        payload = _http_get_json(f"{EASTMONEY_LIST_ENDPOINT}?{urllib.parse.urlencode(params)}", timeout=timeout, retries=retries)
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict) and data.get("total") is not None:
            total = int(data["total"])
        rows = parse_a_share_list(payload)
        if not rows:
            break
        for instrument in rows:
            if instrument.symbol not in seen:
                seen.add(instrument.symbol)
                out.append(instrument)
        if total is not None and page * page_size >= total:
            break
    if not out:
        raise DataError("东方财富全 A 列表为空")
    return out


__all__ = [
    "EASTMONEY_KLINE_ENDPOINT",
    "EASTMONEY_LIST_ENDPOINT",
    "EastmoneyBarProvider",
    "eastmoney_secid",
    "fetch_cn_a_share_list",
    "parse_a_share_list",
    "parse_kline",
]
