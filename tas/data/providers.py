"""数据层 · 行情供应方（``Capability.BARS``）。

四个供应方，全部实现 ``tas/contracts/capabilities.py`` 的 ``BarProvider`` 协议：

============  =========  ==================================================================
provider_id   priority   说明
============  =========  ==================================================================
local         10        本地 CSV / JSON 文件（离线、审计复现、把任何来源落盘后重跑）
tencent       20        **默认数据源**：腾讯行情，纯标准库 ``urllib``，零重依赖
akshare       30        可选：装了 ``akshare`` 才可用；未安装时 ``supports()`` 返回 False
synthetic     100       确定性合成行情（链路验证 / --synthetic），报告必须打横幅
============  =========  ==================================================================

纪律：

- 供应方失败**一律抛** :class:`DataError`（中文、带可操作的提示），由 ``ProviderHub`` 逐级降级；
- 解析与网络分离：腾讯解析是纯函数 :func:`parse_kline`，单测用冻结的真实响应；
- ``adjust`` 口径在数据层统一为 ``qfq`` / ``hfq`` / ``none``，未知值直接报错；
- 供应方是**无状态**的（可被多线程并发调用），内部不缓存、不共享可变状态。
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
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
from .clean import MIN_BARS, clean_ohlc
from .normalize import as_date_str, normalize_adjust

__all__ = [
    "TENCENT_ENDPOINT",
    "TENCENT_ENDPOINTS",
    "TENCENT_MAX_BARS",
    "TencentBarProvider",
    "tencent_code",
    "parse_kline",
    "LocalBarProvider",
    "SyntheticBarProvider",
    "AkshareBarProvider",
]

#: 腾讯前复权日线端点（返回 JSON；中文用 ``\\uXXXX`` 转义，文件名可安全存盘）。
#: 实测 ``web.ifzq.gtimg.cn`` 与 ``ifzq.gtimg.cn`` 是同一接口的两个入口，
#: 其中一个偶发 HTTP 501（CDN/限流差异），按顺序互为备用。
TENCENT_ENDPOINTS: tuple = (
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
    "https://ifzq.gtimg.cn/appstock/app/fqkline/get",
)
TENCENT_ENDPOINT = TENCENT_ENDPOINTS[0]  # 兼容旧引用/describe

#: 腾讯单次最多返回约 800 根（实测 count=800 返回 800 根；>800 会退化为更短的默认窗口）。
TENCENT_MAX_BARS = 800

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_HTTP_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Referer": "https://gu.qq.com/",
    "Accept": "*/*",
}

#: 复权口径 → 腾讯 fq 参数（空字符串 = 不复权）。
_FQ_PARAM = {"qfq": "qfq", "hfq": "hfq", "none": ""}

#: 复权口径 → 响应里可能承载 K 线的键（按优先级）。指数/港股只有不复权的 ``day``。
_KLINE_KEYS = {
    "qfq": ("qfqday", "day"),
    "hfq": ("hfqday", "day"),
    "none": ("day",),
}


# ---------------------------------------------------------------------------
# 通用小工具（无状态）
# ---------------------------------------------------------------------------
def _today() -> str:
    return date.today().isoformat()


def _report_dict(report: Any) -> Dict[str, Any]:
    try:
        return report.as_dict()
    except AttributeError:  # pragma: no cover - 理论上不会发生
        return {}


def _http_get(url: str, timeout: float = 15.0, retries: int = 2) -> bytes:
    """标准库 urllib GET（带 User-Agent、超时与重试）；失败抛中文 :class:`DataError`。"""
    timeout = float(timeout)
    retries = max(0, int(retries))
    last: Optional[BaseException] = None
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(url, headers=_HTTP_HEADERS)
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 固定 https 端点
                return response.read()
        except Exception as exc:  # noqa: BLE001 - 网络/HTTP/编码错误统一重试
            last = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    raise DataError(
        f"腾讯行情请求失败（共尝试 {retries + 1} 次）：{type(last).__name__}: {str(last)[:160]}"
    )


def _empty_kline_frame() -> pd.DataFrame:
    """空行情：列齐、索引是空 DatetimeIndex（交给上层统一判行数）。"""
    index = pd.DatetimeIndex([], name="date")
    return pd.DataFrame({col: pd.Series(dtype=float) for col in (*BAR_COLUMNS, "volume")}, index=index)


def _slice_window(
    frame: pd.DataFrame, start: str, end: str, as_of: str
) -> pd.DataFrame:
    """按 ``[start, end]`` 且 ``<= as_of`` 切片（PIT：截止日之后的数据一律不返回）。"""
    if frame.empty:
        return frame
    lower = pd.Timestamp(start)
    upper = pd.Timestamp(end)
    cutoff = pd.Timestamp(as_of)
    mask = (frame.index >= lower) & (frame.index <= upper) & (frame.index <= cutoff)
    return frame[mask]


def _require_min_bars(frame: pd.DataFrame, instrument: Instrument, extra: str = "") -> None:
    if len(frame) < MIN_BARS:
        suffix = f"；{extra}" if extra else ""
        raise DataError(
            f"行情窗口内仅 {len(frame)} 根，不足 {MIN_BARS} 根，无法计算技术面："
            f"{instrument.display}{suffix}"
        )


# ---------------------------------------------------------------------------
# 腾讯行情（默认供应方，纯标准库）
# ---------------------------------------------------------------------------
def tencent_code(instrument: Instrument) -> str:
    """标量 → 腾讯行情代码：A 股 ``sh600519``、港股 ``hk00700``、美股 ``usAAPL``。

    不支持的市场/品种抛 :class:`DataError`（``supports()`` 据此返回 False，不猜）。
    """
    if not isinstance(instrument, Instrument):
        raise DataError(f"腾讯供应方需要 Instrument，收到 {type(instrument).__name__}")
    market = instrument.market
    kind = instrument.kind
    symbol = instrument.symbol

    if market is Market.CN:
        if kind in (InstrumentKind.FUTURES, InstrumentKind.BOND, InstrumentKind.FUND):
            raise DataError(
                f"腾讯日线接口不支持{kind.text}（{instrument.display}）；"
                "请用 LocalBarProvider 落盘，或安装可选依赖 akshare（pip install 'tas-skill[akshare]'）"
            )
        sym = symbol.lower()
        if sym.startswith("bj"):
            raise DataError(
                f"腾讯日线接口不支持北交所代码（{instrument.display}）：实测返回空数据；"
                "请改用 LocalBarProvider 或 akshare"
            )
        if not re.fullmatch(r"(sh|sz)\d{6}", sym):
            raise DataError(f"腾讯行情 A 股代码需要 sh/sz 前缀：{instrument.display}")
        return sym

    if market is Market.HK:
        if not re.fullmatch(r"\d{5}", symbol):
            raise DataError(f"腾讯行情港股代码需要 5 位数字：{instrument.display}")
        return f"hk{symbol}"

    if market is Market.US:
        sym = symbol.upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", sym):
            raise DataError(f"腾讯行情美股代码不合法：{instrument.display}")
        return f"us{sym}"

    raise DataError(
        f"腾讯行情不支持{market.text}标的（{instrument.display}）："
        "全球指数请用 LocalBarProvider 落盘或安装 akshare"
    )


def _looks_like_rows(value: Any) -> bool:
    return isinstance(value, list) and (not value or isinstance(value[0], (list, tuple)))


def parse_kline(
    payload: Any,
    instrument: Instrument,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """**纯函数**：腾讯 fqkline 响应 → 标准 OHLCV DataFrame（无网络、无磁盘 IO）。

    真实响应结构（2026-11 实测，见 ``tests/fixtures/tencent_600519.json``）::

        {"code":0,"msg":"",
         "data":{"sh600519":{
             "qfqday":[["2026-11-10","1438.230","1439.000","1444.500","1431.260","23038.000"], ...],
             "qt":{...}, "mx_price":..., "prec":..., "version":"16"}}}

    行格式固定为 ``[date, open, close, high, low, volume]``（**先 close 后 high/low**），
    靠后的附加字段（成交额等）忽略；指数/港股响应只有 ``day`` 键，自动回退。

    无法解析的结构抛 :class:`DataError`；``data`` 内没有 K 线时返回空 DataFrame
    （行数不足由调用方按 ``MIN_BARS`` 判定并给出可操作提示）。
    """
    adj = normalize_adjust(adjust)
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = json.loads(bytes(payload).decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:
            raise DataError(f"腾讯行情响应不是合法 JSON：{exc}") from exc
    elif isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise DataError(f"腾讯行情响应不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise DataError(f"腾讯行情响应应为 JSON 对象，收到 {type(payload).__name__}")

    data = payload.get("data")
    if data is None:
        raise DataError(
            f"腾讯行情响应缺少 data 字段（code={payload.get('code')!r}，"
            f"msg={str(payload.get('msg') or '')[:80]!r}）"
        )
    if not isinstance(data, dict):
        raise DataError(f"腾讯行情响应的 data 字段应为对象，收到 {type(data).__name__}")
    if not data:
        return _empty_kline_frame()

    sub: Optional[dict] = None
    try:
        code = tencent_code(instrument)
    except DataError:
        code = ""
    if code and isinstance(data.get(code), dict):
        sub = data[code]
    if sub is None:
        # 兼容调用方传入的 instrument 代码与响应键不完全一致（例如测试注入的样例）。
        for value in data.values():
            if isinstance(value, dict) and any(k in value for k in ("qfqday", "hfqday", "day")):
                sub = value
                break
    if sub is None:
        return _empty_kline_frame()

    rows: List[Any] = []
    for key in _KLINE_KEYS[adj]:
        candidate = sub.get(key)
        if _looks_like_rows(candidate):
            rows = candidate
            if rows:
                break
    if not rows:
        return _empty_kline_frame()

    records = []
    for index, row in enumerate(rows):
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            raise DataError(
                "腾讯 K 线行字段不足：期望至少 6 列 "
                "[date, open, close, high, low, volume]，"
                f"第 {index + 1} 行只有 {len(row) if isinstance(row, (list, tuple)) else '?'} 列："
                f"{str(row)[:80]}"
            )
        records.append(
            {
                "date": row[0],
                "open": row[1],
                "close": row[2],
                "high": row[3],
                "low": row[4],
                "volume": row[5],
            }
        )

    frame = pd.DataFrame(records)
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    if frame["date"].isna().any():
        bad = int(frame["date"].isna().sum())
        raise DataError(f"腾讯 K 线有 {bad} 行日期无法解析，响应格式可能已变更")
    for col in ("open", "high", "low", "close", "volume"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce").astype(float)
    frame = frame.set_index("date")
    frame.index.name = "date"
    return frame[list(BAR_COLUMNS) + ["volume"]]


class TencentBarProvider:
    """腾讯行情供应方：A 股个股/ETF/指数 + 港股（美股仅尽力而为）。

    ``fetch_bars`` 内部依次：拼 URL → urllib 取 JSON（15s 超时、重试 2 次）→
    :func:`parse_kline` 纯解析 → :func:`clean_ohlc` 清洗 → 按窗口与 ``as_of`` 截断（PIT）。
    """

    provider_id = "tencent"
    capability = Capability.BARS
    priority = 20

    def __init__(self, timeout: float = 15.0, retries: int = 2, max_bars: int = TENCENT_MAX_BARS) -> None:
        if max_bars < MIN_BARS:
            raise DataError(f"max_bars 不能小于 {MIN_BARS}（收到 {max_bars}）")
        self.timeout = float(timeout)
        self.retries = int(retries)
        self.max_bars = int(min(max_bars, TENCENT_MAX_BARS))

    # -- 协议 ---------------------------------------------------------------
    def supports(self, instrument: Instrument) -> bool:
        try:
            tencent_code(instrument)
        except (DataError, TypeError, AttributeError):
            return False
        return True

    def describe(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "capability": self.capability.value,
            "priority": self.priority,
            "display_name": "腾讯行情（纯标准库 urllib）",
            "markets": ["cn", "hk", "us"],
            "kinds": ["stock", "etf", "index"],
            "adjust": ["qfq", "hfq", "none"],
            "endpoint": list(TENCENT_ENDPOINTS),
            "max_bars_per_request": self.max_bars,
            "timeout_s": self.timeout,
            "retries": self.retries,
            "note": (
                "A 股/ETF/指数需 sh/sz 前缀；港股返回不复权；"
                "美股接口数据稀疏，v1 仅尽力而为（行数不足会抛 DataError 并降级）"
            ),
        }

    # -- 取数 ---------------------------------------------------------------
    def fetch_bars(
        self,
        instrument: Instrument,
        start: str = "2018-01-01",
        end: Optional[str] = None,
        adjust: str = "qfq",
        as_of: Optional[str] = None,
    ) -> BarFrame:
        if not self.supports(instrument):
            raise DataError(f"腾讯行情不支持标的 {instrument.display}（{instrument.key}）")
        code = tencent_code(instrument)
        adj = normalize_adjust(adjust)
        start_s = as_date_str(start, default="2018-01-01", field="start")
        end_s = as_date_str(end, default=_today(), field="end")
        as_of_s = as_date_str(as_of, default=end_s, field="as_of")
        if end_s > as_of_s:
            end_s = as_of_s  # PIT：截止日之后不取
        if start_s > end_s:
            raise DataError(f"起始日 {start_s} 晚于截止日 {end_s}（{instrument.display}）")

        param = f"{code},day,{start_s},{end_s},{self.max_bars},{_FQ_PARAM[adj]}"
        quoted = urllib.parse.quote(param, safe=",")
        endpoint_errors: List[str] = []
        raw: Optional[bytes] = None
        used_endpoint = ""
        for endpoint in TENCENT_ENDPOINTS:
            try:
                raw = _http_get(f"{endpoint}?param={quoted}", timeout=self.timeout, retries=self.retries)
                used_endpoint = endpoint
                break
            except DataError as exc:
                endpoint_errors.append(f"{endpoint.split('//', 1)[-1].split('/', 1)[0]}：{str(exc)[:100]}")
        if raw is None:
            raise DataError(
                f"腾讯行情全部端点失败（{len(TENCENT_ENDPOINTS)} 个）：" + "；".join(endpoint_errors)
            )
        url = f"{used_endpoint}?param={quoted}"
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:
            raise DataError(
                f"腾讯行情响应不是合法 JSON（{instrument.display}，code={code}）：{exc}"
            ) from exc
        parsed = parse_kline(payload, instrument, adj)
        if parsed.empty:
            raise DataError(
                f"腾讯行情返回空数据：{instrument.display}（code={code}，{start_s}~{end_s}，"
                f"复权={adj}）；请检查代码写法或改用 LocalBarProvider / akshare"
            )

        frame, report = clean_ohlc(parsed, adjust=adj)
        frame = _slice_window(frame, start_s, end_s, as_of_s)
        extra = ""
        if instrument.market is Market.US:
            extra = "腾讯美股 K 线接口只返回稀疏占位行，v1 不支持美股；请改用 akshare 或本地落盘"
        _require_min_bars(frame, instrument, extra=extra)

        limit_note = ""
        if len(parsed) >= self.max_bars:
            limit_note = (
                f"腾讯单次上限约 {self.max_bars} 根，本次已取满：实际区间 "
                f"{frame.index[0].date()} ~ {frame.index[-1].date()}；"
                "需要更长历史请用 LocalBarProvider 分段落盘后重跑，或安装 akshare"
            )
        elif frame.index[0] > pd.Timestamp(start_s):
            limit_note = (
                f"接口仅返回 {len(frame)} 根（最早 {frame.index[0].date()}，"
                f"晚于请求起始 {start_s}）；可能受腾讯单次 {self.max_bars} 根上限限制"
            )

        meta = {
            "provider": self.provider_id,
            "code": code,
            "endpoint": url,
            "request": {
                "param": param,
                "start": start_s,
                "end": end_s,
                "as_of": as_of_s,
                "adjust": adj,
                "count": self.max_bars,
            },
            "rows_raw": int(len(parsed)),
            "rows": int(len(frame)),
            "limit_note": limit_note,
            "clean_report": _report_dict(report),
        }
        if instrument.market is Market.HK:
            meta["adjust_note"] = (
                "腾讯港股 K 线接口只返回不复权序列（请求 qfq/hfq 时响应仍只有 day 键）；"
                "adjust 字段按请求口径记录，形态指标请按不复权理解"
            )
        return BarFrame(
            instrument=instrument,
            frame=frame,
            source=self.provider_id,
            adjust=adj,
            as_of=as_of_s,
            meta=meta,
        )


# ---------------------------------------------------------------------------
# 本地文件供应方（离线 / 审计复现）
# ---------------------------------------------------------------------------
class LocalBarProvider:
    """从 ``root`` 目录读取已落盘的行情文件。

    文件命名（按优先级）：``<market>_<symbol>.csv|.json``（如 ``cn_sh600519.csv``）、
    ``<symbol>.csv|.json``。CSV 列：``date,open,high,low,close[,volume,amount]``；
    JSON 结构：``{"instrument": {...}, "bars": [...]}``，``bars`` 支持两种写法：

    - ``[{"date": "...", "open": 1.0, "high": ..., "low": ..., "close": ..., "volume": ...}, ...]``
    - ``[["2024-01-02", 开, 收, 高, 低, 量, 额], ...]``（与腾讯 K 线行格式一致）

    本地文件优先于网络：审计复现、断网演示、把任何来源的历史落盘后重跑都用它。
    """

    provider_id = "local"
    capability = Capability.BARS
    priority = 10

    def __init__(self, root: str | Path) -> None:
        if root is None or str(root).strip() == "":
            raise DataError("LocalBarProvider 需要 root 目录")
        self.root = Path(root)

    # -- 协议 ---------------------------------------------------------------
    def _candidates(self, instrument: Instrument) -> List[Path]:
        if not isinstance(instrument, Instrument):
            return []
        stems = [
            instrument.key.replace(":", "_"),  # cn_sh600519
            f"{instrument.market.value}_{instrument.symbol}",
            instrument.symbol,
            instrument.symbol.replace("^", "idx_").replace(".", "_"),
        ]
        seen: List[str] = []
        for stem in stems:
            if stem and stem not in seen:
                seen.append(stem)
        return [self.root / f"{stem}{ext}" for stem in seen for ext in (".csv", ".json")]

    def supports(self, instrument: Instrument) -> bool:
        try:
            return any(path.is_file() for path in self._candidates(instrument))
        except OSError:
            return False

    def describe(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "capability": self.capability.value,
            "priority": self.priority,
            "display_name": "本地文件（离线/审计）",
            "root": str(self.root),
            "formats": ["csv", "json"],
            "note": "root 下存在 <market>_<symbol>.csv|json 时才支持该标的",
        }

    # -- 读取 ---------------------------------------------------------------
    def _read_csv(self, path: Path) -> pd.DataFrame:
        frame: Optional[pd.DataFrame] = None
        last: Optional[BaseException] = None
        for encoding in ("utf-8-sig", "gbk"):
            try:
                frame = pd.read_csv(path, encoding=encoding)
                break
            except UnicodeDecodeError as exc:
                last = exc
            except Exception as exc:  # noqa: BLE001 - 解析错误统一转数据层错误
                raise DataError(f"本地行情 CSV 解析失败：{path}（{type(exc).__name__}: {exc}）") from exc
        if frame is None:
            raise DataError(f"本地行情 CSV 读取失败：{path}（{type(last).__name__}: {last}）")
        if frame.empty:
            raise DataError(f"本地行情 CSV 为空：{path}")
        return frame

    def _read_json(self, path: Path) -> pd.DataFrame:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DataError(f"本地行情 JSON 读取失败：{path}（{exc}）") from exc
        try:
            return self._json_to_frame(payload, path)
        except DataError:
            raise
        except Exception as exc:  # noqa: BLE001 - 结构错误统一转数据层错误
            raise DataError(f"本地行情 JSON 解析失败：{path}（{type(exc).__name__}: {exc}）") from exc

    def _json_to_frame(self, payload: Any, path: Path) -> pd.DataFrame:
        if isinstance(payload, dict) and "bars" in payload:
            rows = payload.get("bars")
        elif isinstance(payload, list):
            rows = payload
        else:
            raise DataError(
                f"本地行情 JSON 结构不符：{path}；需要 "
                '{"instrument": {...}, "bars": [...]} 或 bars 数组'
            )
        if not isinstance(rows, list) or not rows:
            raise DataError(f"本地行情 JSON 的 bars 为空或不是数组：{path}")
        if isinstance(rows[0], dict):
            return pd.DataFrame(rows)
        if isinstance(rows[0], (list, tuple)):
            records = []
            for index, row in enumerate(rows):
                if len(row) < 6:
                    raise DataError(
                        f"本地行情 JSON 第 {index + 1} 行字段不足 6 列"
                        "（date,open,close,high,low,volume[,amount]）："
                        f"{str(row)[:80]}"
                    )
                record = {
                    "date": row[0],
                    "open": row[1],
                    "close": row[2],
                    "high": row[3],
                    "low": row[4],
                    "volume": row[5],
                }
                if len(row) >= 7:
                    record["amount"] = row[6]
                records.append(record)
            return pd.DataFrame(records)
        raise DataError(f"本地行情 JSON 的 bars 行格式不支持：{path}")

    def fetch_bars(
        self,
        instrument: Instrument,
        start: str = "2018-01-01",
        end: Optional[str] = None,
        adjust: str = "qfq",
        as_of: Optional[str] = None,
    ) -> BarFrame:
        adj = normalize_adjust(adjust)
        start_s = as_date_str(start, default="2018-01-01", field="start")
        end_s = as_date_str(end, default=_today(), field="end")
        as_of_s = as_date_str(as_of, default=end_s, field="as_of")
        if end_s > as_of_s:
            end_s = as_of_s
        if start_s > end_s:
            raise DataError(f"起始日 {start_s} 晚于截止日 {end_s}（{instrument.display}）")

        path = next((p for p in self._candidates(instrument) if p.is_file()), None)
        if path is None:
            tried = "、".join(str(p) for p in self._candidates(instrument)[:4])
            raise DataError(
                f"本地目录没有 {instrument.display} 的行情文件（查找过：{tried}）；"
                "请先落盘 CSV/JSON，或改用 tencent / synthetic 供应方"
            )

        raw = self._read_csv(path) if path.suffix.lower() == ".csv" else self._read_json(path)
        frame, report = clean_ohlc(raw, adjust=adj)
        frame = _slice_window(frame, start_s, end_s, as_of_s)
        _require_min_bars(frame, instrument, extra=f"文件名 {path.name}")
        meta = {
            "provider": self.provider_id,
            "path": str(path),
            "rows_raw": int(len(raw)),
            "rows": int(len(frame)),
            "clean_report": _report_dict(report),
        }
        return BarFrame(
            instrument=instrument,
            frame=frame,
            source=self.provider_id,
            adjust=adj,
            as_of=as_of_s,
            meta=meta,
        )


# ---------------------------------------------------------------------------
# 合成供应方（链路验证 / --synthetic）
# ---------------------------------------------------------------------------
def _synthetic_close(seed: int, bars: int) -> np.ndarray:
    """确定性收盘价：若干「趋势 + 震荡」regime 拼接，保证分型/笔/段/势四层都会翻转。"""
    rng = np.random.default_rng(int(seed))
    returns = np.empty(bars, dtype=float)
    index = 0
    while index < bars:
        length = int(rng.integers(60, 220))
        drift = float(rng.choice([-0.0012, -0.0004, 0.0, 0.0005, 0.0013]))
        vol = float(rng.choice([0.006, 0.012, 0.02]))
        chunk = rng.normal(drift, vol, size=min(length, bars - index))
        returns[index : index + len(chunk)] = chunk
        index += len(chunk)
    close = 100.0 * np.exp(np.cumsum(np.clip(returns, -0.09, 0.09)))
    return close.astype(float)


class SyntheticBarProvider:
    """确定性合成行情：同一 ``seed`` 同一份数据（无网络、无磁盘 IO）。

    生成方式：按「趋势段 + 震荡段」拼接的随机游走，段长 60~220 根、含五档漂移，
    覆盖上涨/下跌/震荡 regime，使分型、笔、段、势四层都有翻转、8 类方向都能出现。
    **合成数据只用于链路验证**，报告层必须打「合成数据」横幅，不得当作真实行情汇报。
    """

    provider_id = "synthetic"
    capability = Capability.BARS
    priority = 100

    def __init__(self, seed: int = 20260101, bars: int = 1200) -> None:
        if bars < MIN_BARS:
            raise DataError(f"SyntheticBarProvider 至少需要 {MIN_BARS} 根（收到 {bars}）")
        self.seed = int(seed)
        self.bars = int(bars)

    # -- 协议 ---------------------------------------------------------------
    def supports(self, instrument: Instrument) -> bool:
        return isinstance(instrument, Instrument)

    def describe(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "capability": self.capability.value,
            "priority": self.priority,
            "display_name": "合成行情（链路验证）",
            "synthetic": True,
            "seed": self.seed,
            "bars": self.bars,
            "note": "确定性随机游走；只用于验证链路，报告必须标注合成数据，不得当作真实行情",
        }

    # -- 生成 ---------------------------------------------------------------
    def _make_frame(self, end_ts: pd.Timestamp) -> pd.DataFrame:
        close = _synthetic_close(self.seed, self.bars)
        rng = np.random.default_rng(self.seed + 1)
        n = close.size
        previous = np.r_[close[0], close[:-1]]
        open_ = previous * (1.0 + rng.normal(0.0, 0.002, n))
        high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, 0.004, n)))
        low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, 0.004, n)))
        volume = rng.integers(50_000, 500_000, n).astype(float)
        index = pd.bdate_range(end=end_ts, periods=n)
        # pandas 在 end 落在周末时可能返回 n-1 根；补齐到精确 n 根。
        if len(index) < n:
            index = pd.bdate_range(end=end_ts, periods=n + (n - len(index)))[-n:]
        index.name = "date"
        return pd.DataFrame(
            {
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "amount": volume * close,
            },
            index=index,
        )

    def fetch_bars(
        self,
        instrument: Instrument,
        start: str = "2018-01-01",
        end: Optional[str] = None,
        adjust: str = "qfq",
        as_of: Optional[str] = None,
    ) -> BarFrame:
        if not self.supports(instrument):
            raise DataError(f"合成供应方需要 Instrument，收到 {type(instrument).__name__}")
        adj = normalize_adjust(adjust)
        start_s = as_date_str(start, default="2018-01-01", field="start")
        end_s = as_date_str(end, default=_today(), field="end")
        as_of_s = as_date_str(as_of, default=end_s, field="as_of")
        if end_s > as_of_s:
            end_s = as_of_s
        end_ts = pd.Timestamp(end_s)
        frame = self._make_frame(end_ts)
        frame, report = clean_ohlc(frame, adjust=adj)
        frame = _slice_window(frame, start_s, end_s, as_of_s)
        _require_min_bars(frame, instrument, extra=f"合成种子 {self.seed}")
        meta = {
            "provider": self.provider_id,
            "synthetic": True,
            "seed": self.seed,
            "bars": self.bars,
            "rows": int(len(frame)),
            "clean_report": _report_dict(report),
            "note": "合成数据仅用于链路验证，不得当作真实行情汇报",
        }
        return BarFrame(
            instrument=instrument,
            frame=frame,
            source=self.provider_id,
            adjust=adj,
            as_of=as_of_s,
            meta=meta,
        )


# ---------------------------------------------------------------------------
# 可选 akshare 供应方（未安装不影响主链路）
# ---------------------------------------------------------------------------
class AkshareBarProvider:
    """可选 akshare 供应方：装了 ``akshare`` 才可用，未安装时 ``supports()`` 返回 False。

    绝不把 ``ImportError`` 冒到上层：``supports()`` 静默返回 False，``fetch_bars``
    抛的是中文 :class:`DataError`（上层据此降级到其它供应方）。
    """

    provider_id = "akshare"
    capability = Capability.BARS
    priority = 30

    def __init__(self) -> None:
        self._import_error: Optional[BaseException] = None
        self._ak: Any = None
        try:  # 仅探测，不抛给上层
            import akshare as ak  # noqa: F401 - 可选依赖

            self._ak = ak
        except Exception as exc:  # noqa: BLE001 - ImportError 及其它环境问题统一降级
            self._import_error = exc

    # -- 协议 ---------------------------------------------------------------
    def supports(self, instrument: Instrument) -> bool:
        if self._ak is None:
            return False
        if not isinstance(instrument, Instrument):
            return False
        if instrument.market is Market.CN:
            return instrument.kind in (
                InstrumentKind.STOCK,
                InstrumentKind.ETF,
                InstrumentKind.INDEX,
                InstrumentKind.BOND,
            )
        if instrument.market is Market.HK:
            return instrument.kind in (InstrumentKind.STOCK, InstrumentKind.ETF)
        if instrument.market is Market.US:
            return instrument.kind is InstrumentKind.STOCK
        return False

    def describe(self) -> Dict[str, Any]:
        if self._ak is None:
            return {
                "provider_id": self.provider_id,
                "capability": self.capability.value,
                "priority": self.priority,
                "display_name": "akshare（可选，未安装）",
                "available": False,
                "reason": (
                    "未安装 akshare：pip install 'tas-skill[akshare]' 后自动可用；"
                    "默认腾讯行情不依赖它"
                ),
            }
        return {
            "provider_id": self.provider_id,
            "capability": self.capability.value,
            "priority": self.priority,
            "display_name": "akshare（可选）",
            "available": True,
            "markets": ["cn", "hk", "us"],
            "adjust": ["qfq", "hfq", "none"],
        }

    def _require_akshare(self) -> Any:
        if self._ak is None:
            detail = f"（导入错误：{type(self._import_error).__name__}: {self._import_error}）" if self._import_error else ""
            raise DataError(
                "akshare 未安装或导入失败，无法用它取数"
                f"{detail}；安装方式：pip install 'tas-skill[akshare]'"
            )
        return self._ak

    # -- 取数 ---------------------------------------------------------------
    def _fetch_raw(self, instrument: Instrument, start: str, end: str, adjust: str) -> pd.DataFrame:
        ak = self._require_akshare()
        start_compact = start.replace("-", "")
        end_compact = end.replace("-", "")
        ak_adjust = "" if adjust == "none" else adjust
        symbol = instrument.symbol
        digits = re.sub(r"^(sh|sz|bj)", "", symbol, flags=re.IGNORECASE)

        if instrument.market is Market.CN and instrument.kind is InstrumentKind.ETF:
            return ak.fund_etf_hist_em(
                symbol=digits, period="daily", start_date=start_compact, end_date=end_compact, adjust=ak_adjust
            )
        if instrument.market is Market.CN and instrument.kind is InstrumentKind.INDEX:
            try:
                return ak.index_zh_a_hist(
                    symbol=digits, period="daily", start_date=start_compact, end_date=end_compact
                )
            except Exception:  # noqa: BLE001 - 旧接口兜底
                return ak.stock_zh_index_daily(symbol=symbol.lower())
        if instrument.market is Market.CN and instrument.kind is InstrumentKind.BOND:
            return ak.bond_zh_hs_daily(symbol=symbol.lower())
        if instrument.market is Market.CN:
            return ak.stock_zh_a_hist(
                symbol=digits, period="daily", start_date=start_compact, end_date=end_compact, adjust=ak_adjust
            )
        if instrument.market is Market.HK:
            return ak.stock_hk_hist(
                symbol=digits, period="daily", start_date=start_compact, end_date=end_compact, adjust=ak_adjust
            )
        if instrument.market is Market.US:
            return ak.stock_us_hist(
                symbol=instrument.symbol, period="daily", start_date=start_compact, end_date=end_compact, adjust=ak_adjust
            )
        raise DataError(f"akshare 供应方不支持该市场：{instrument.display}")

    def fetch_bars(
        self,
        instrument: Instrument,
        start: str = "2018-01-01",
        end: Optional[str] = None,
        adjust: str = "qfq",
        as_of: Optional[str] = None,
    ) -> BarFrame:
        if not self.supports(instrument):
            raise DataError(f"akshare 供应方不可用（未安装或标的不支持）：{instrument.display}")
        adj = normalize_adjust(adjust)
        start_s = as_date_str(start, default="2018-01-01", field="start")
        end_s = as_date_str(end, default=_today(), field="end")
        as_of_s = as_date_str(as_of, default=end_s, field="as_of")
        if end_s > as_of_s:
            end_s = as_of_s
        try:
            raw = self._fetch_raw(instrument, start_s, end_s, adj)
        except DataError:
            raise
        except Exception as exc:  # noqa: BLE001 - 第三方库异常统一转数据层错误
            raise DataError(
                f"akshare 取数失败（{instrument.display}，{start_s}~{end_s}）："
                f"{type(exc).__name__}: {str(exc)[:160]}"
            ) from exc
        if raw is None or len(raw) == 0:
            raise DataError(f"akshare 返回空数据：{instrument.display}（{start_s}~{end_s}）")
        frame, report = clean_ohlc(raw, adjust=adj)
        frame = _slice_window(frame, start_s, end_s, as_of_s)
        _require_min_bars(frame, instrument, extra="akshare 返回数据不足")
        meta = {
            "provider": self.provider_id,
            "rows_raw": int(len(raw)),
            "rows": int(len(frame)),
            "clean_report": _report_dict(report),
        }
        return BarFrame(
            instrument=instrument,
            frame=frame,
            source=self.provider_id,
            adjust=adj,
            as_of=as_of_s,
            meta=meta,
        )
