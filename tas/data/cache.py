"""数据层 · 确定性磁盘缓存（``<root>/<key>.csv`` + ``<key>.json``）。

设计要点（对应 ``tas/data/API.md`` §4）：

- **缓存键 = instrument + adjust + start + end + as_of**：任一维度变化都不会串味；
- **坏文件容错**：CSV/JSON 任一个损坏/缺失，当作未命中并删除残留文件，绝不让整个技能崩；
- **线程安全**：``get/put/clear`` 全程持 ``threading.RLock``（``ProviderHub`` 会被
  ``ThreadPoolExecutor`` 并发调用）；写盘用「临时文件 + ``os.replace``」，避免读到半截文件；
- **默认根目录** ``~/.cache/tas``，可用环境变量 ``TAS_CACHE`` 覆盖；测试必须传 ``tmp_path``；
- 写缓存失败不影响取数（缓存是加速，不是正确性前提）。

``meta`` JSON 字段：``instrument / source / adjust / as_of / rows / created_at /
first_date / last_date / columns / clean_report / meta``。
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Union

import pandas as pd

from ..contracts import BarFrame, Instrument, InstrumentKind, Market
from ..contracts.interop import dumps, sha256_json, to_jsonable

__all__ = [
    "DEFAULT_CACHE_ENV",
    "DISK_SUFFIX_CSV",
    "DISK_SUFFIX_JSON",
    "DiskCache",
    "cache_key",
    "default_cache_dir",
]

#: 环境变量：覆盖缓存根目录（优先级高于默认 ``~/.cache/tas``）。
DEFAULT_CACHE_ENV = "TAS_CACHE"

DISK_SUFFIX_CSV = ".csv"
DISK_SUFFIX_JSON = ".json"

_SAFE_CHARS = re.compile(r"[^A-Za-z0-9_-]+")


def default_cache_dir() -> Path:
    """默认缓存根目录：``$TAS_CACHE`` 或 ``~/.cache/tas``（不创建目录，不写用户目录）。"""
    override = os.environ.get(DEFAULT_CACHE_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "tas"


def cache_key(
    instrument: Instrument,
    start: Optional[str],
    end: Optional[str],
    adjust: str,
    as_of: Optional[str],
) -> str:
    """稳定缓存键：``<market>_<symbol>_<adjust>_<sha256 前 20 位>``。

    哈希输入包含 instrument 主键（市场/品种/代码）与 start/end/adjust/as_of 五个维度，
    确保任一变化都不会命中旧缓存。
    """
    if not isinstance(instrument, Instrument):
        raise TypeError(f"cache_key 需要 Instrument，收到 {type(instrument).__name__}")
    payload: Dict[str, Any] = {
        "instrument": instrument.key,
        "market": instrument.market.value,
        "kind": instrument.kind.value,
        "adjust": str(adjust or ""),
        "start": str(start or ""),
        "end": str(end or ""),
        "as_of": str(as_of or ""),
    }
    digest = sha256_json(payload)[:20]
    readable = _SAFE_CHARS.sub("_", f"{instrument.market.value}_{instrument.symbol}_{adjust or 'none'}")
    return f"{readable}_{digest}"


class DiskCache:
    """磁盘缓存：一个键对应「一份 CSV 行情 + 一份 JSON meta」。

    线程安全：``get/put/clear`` 都持有实例级 ``RLock``；同一个 ``DiskCache`` 实例可以被
    ``ProviderHub`` 的线程池并发安全地使用。
    """

    def __init__(self, root: Union[str, Path, None] = None, enabled: bool = True) -> None:
        self.root = Path(root).expanduser() if root is not None else default_cache_dir()
        self.enabled = bool(enabled)
        self._lock = threading.RLock()

    # -- 键 ---------------------------------------------------------------
    def key(
        self,
        instrument: Instrument,
        start: Optional[str] = None,
        end: Optional[str] = None,
        adjust: str = "qfq",
        as_of: Optional[str] = None,
    ) -> str:
        return cache_key(instrument, start, end, adjust, as_of)

    # -- 路径 -------------------------------------------------------------
    def _paths(self, key: str) -> tuple[Path, Path]:
        return self.root / f"{key}{DISK_SUFFIX_CSV}", self.root / f"{key}{DISK_SUFFIX_JSON}"

    def _remove(self, key: str) -> None:
        csv_path, json_path = self._paths(key)
        for path in (csv_path, json_path):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

    # -- 读 -----------------------------------------------------------------
    def get(self, key: str) -> Optional[BarFrame]:
        """命中返回 ``BarFrame``；未命中或文件损坏返回 ``None``（坏文件顺手删掉）。"""
        if not self.enabled or not key:
            return None
        with self._lock:
            csv_path, json_path = self._paths(key)
            if not csv_path.is_file() and not json_path.is_file():
                return None
            if not (csv_path.is_file() and json_path.is_file()):
                # 半截缓存（只有一半文件）：视为坏缓存清掉。
                self._remove(key)
                return None
            try:
                meta = json.loads(json_path.read_text(encoding="utf-8"))
                frame = pd.read_csv(csv_path, index_col=0, parse_dates=True)
                frame.index = pd.to_datetime(frame.index)
                if frame.index.tz is not None:
                    frame.index = frame.index.tz_localize(None)
                frame.index.name = "date"
                instrument = self._instrument_from_meta(meta["instrument"])
                bar = BarFrame(
                    instrument=instrument,
                    frame=frame,
                    source=str(meta.get("source", "")),
                    adjust=str(meta.get("adjust", "qfq")),
                    as_of=str(meta.get("as_of", "")),
                    meta=dict(meta.get("meta") or {}),
                )
            except Exception:  # noqa: BLE001 - 坏缓存绝不外抛
                self._remove(key)
                return None
            bar.frame.attrs["cache"] = {
                "key": key,
                "created_at": str(meta.get("created_at", "")),
                "clean_report": meta.get("clean_report") or {},
            }
            return bar

    @staticmethod
    def _instrument_from_meta(data: Any) -> Instrument:
        if not isinstance(data, dict) or not data.get("symbol"):
            raise ValueError("缓存 meta 缺少 instrument.symbol")
        return Instrument(
            symbol=str(data["symbol"]),
            market=Market(str(data.get("market", Market.CN.value))),
            kind=InstrumentKind(str(data.get("kind", InstrumentKind.STOCK.value))),
            name=str(data.get("name", "") or ""),
            currency=str(data.get("currency", "CNY") or "CNY"),
        )

    # -- 写 -----------------------------------------------------------------
    def put(self, key: str, bar: BarFrame) -> None:
        """写入缓存；任何 IO 失败都静默忽略（缓存失败不影响取数正确性）。"""
        if not self.enabled or not key or not isinstance(bar, BarFrame):
            return
        with self._lock:
            csv_path, json_path = self._paths(key)
            token = uuid.uuid4().hex[:12]
            tmp_csv = self.root / f".{key}.{token}.csv.tmp"
            tmp_json = self.root / f".{key}.{token}.json.tmp"
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                bar.frame.to_csv(tmp_csv, encoding="utf-8")
                meta: Dict[str, Any] = {
                    "instrument": to_jsonable(bar.instrument.as_dict()),
                    "source": bar.source,
                    "adjust": bar.adjust,
                    "as_of": bar.as_of,
                    "rows": int(len(bar.frame)),
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                    "first_date": bar.first_date,
                    "last_date": bar.last_date,
                    "columns": list(bar.frame.columns),
                    "clean_report": to_jsonable(bar.frame.attrs.get("clean_report", {})),
                    "meta": to_jsonable(bar.meta),
                }
                tmp_json.write_text(dumps(meta, indent=2) + "\n", encoding="utf-8")
                os.replace(tmp_csv, csv_path)
                os.replace(tmp_json, json_path)
            except Exception:  # noqa: BLE001 - 写缓存失败绝不影响主流程
                for path in (tmp_csv, tmp_json):
                    try:
                        path.unlink()
                    except OSError:
                        pass

    # -- 清理 ---------------------------------------------------------------
    def clear(self) -> int:
        """删除缓存目录下所有缓存条目，返回删除的条目数（坏文件/半截缓存也算条目）。"""
        if not self.enabled:
            return 0
        with self._lock:
            if not self.root.is_dir():
                return 0
            keys = set()
            for path in list(self.root.iterdir()):
                if not path.is_file():
                    continue
                name = path.name
                if name.startswith("."):
                    continue
                if name.endswith(DISK_SUFFIX_CSV):
                    keys.add(name[: -len(DISK_SUFFIX_CSV)])
                elif name.endswith(DISK_SUFFIX_JSON):
                    keys.add(name[: -len(DISK_SUFFIX_JSON)])
            removed = 0
            for key in keys:
                self._remove(key)
                removed += 1
            return removed

    def __repr__(self) -> str:  # pragma: no cover - 仅调试
        return f"<DiskCache root={self.root} enabled={self.enabled}>"
