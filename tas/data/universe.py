"""数据层 · 选股池（universe）加载。

``spec/universe/*.json`` 结构::

    {"as_of": "2026-11-13",
     "description": "示例选股池……",
     "instruments": [{"symbol": "sh600519", "market": "cn", "kind": "stock", "name": "贵州茅台"}, ...]}

纪律：

- 每条都走 :func:`tas.data.normalize.normalize` 校验代码写法；声明的 ``market`` / ``kind``
  与代码识别结果不一致时报错（不静默改用户声明）；
- 同一 ``market:symbol`` 去重（保留第一条）；
- 所有错误信息带**条目序号 + 文件行号**，方便用户直接改文件；
- 预留：以后 ``IndexMembersProvider`` 提供的成分股直接产出同样的 ``list[Instrument]``，
  选股管线不区分来源。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

from ..contracts import DataError, Instrument, InstrumentKind, Market
from .normalize import normalize

__all__ = ["load_universe", "parse_universe"]


def _locate(raw_text: str, needle: str, cursor: int = 0) -> Tuple[int, int]:
    """在原文里找 ``needle``，返回 ``(行号从 1 起, 结束位置)``；找不到返回 ``(0, cursor)``。"""
    if not raw_text or not needle:
        return 0, cursor
    position = raw_text.find(needle, cursor)
    if position < 0:
        return 0, cursor
    line = raw_text.count("\n", 0, position) + 1
    return line, position + len(needle)


def parse_universe(
    payload: Any,
    as_of: str = "",
    source: str = "",
    raw_text: str = "",
) -> List[Instrument]:
    """解析已加载的 universe JSON 对象；``raw_text`` 仅供错误信息定位行号。"""
    where = source or "universe"
    if isinstance(payload, dict):
        items = payload.get("instruments")
        file_as_of = str(payload.get("as_of", "") or "").strip()
        if items is None:
            raise DataError(
                f"{where} 缺少 instruments 字段；需要 "
                '{"as_of": "...", "instruments": [{"symbol": "...", ...}]}'
            )
    elif isinstance(payload, list):
        items = payload
        file_as_of = ""
    else:
        raise DataError(
            f"{where} 顶层应为对象（含 instruments 字段）或数组，收到 {type(payload).__name__}"
        )

    requested_as_of = str(as_of or "").strip()
    if requested_as_of and file_as_of and requested_as_of < file_as_of:
        raise DataError(
            f"PIT 违规：选股池快照日 {file_as_of} 晚于请求截止日 {requested_as_of}（{where}）；"
            "请换用更早的快照或放宽 as_of"
        )

    if not isinstance(items, list):
        raise DataError(f"{where} 的 instruments 应为数组，收到 {type(items).__name__}")

    instruments: List[Instrument] = []
    seen: Dict[str, Instrument] = {}
    cursor = 0
    for index, item in enumerate(items):
        label = f"instruments 第 {index} 条"
        if not isinstance(item, dict):
            raise DataError(f"{where} {label} 应为对象，收到 {type(item).__name__}")
        symbol = item.get("symbol")
        if not isinstance(symbol, str) or not symbol.strip():
            raise DataError(f"{where} {label} 缺少 symbol（字符串），例如 \"sh600519\"")
        line, cursor = _locate(raw_text, f'"{symbol}"', cursor)
        prefix = f"{where} {label}"
        if line:
            prefix += f"（第 {line} 行）"

        name = item.get("name", "")
        if name is not None and not isinstance(name, str):
            raise DataError(f"{prefix} name 应为字符串，收到 {type(name).__name__}")
        try:
            instrument = normalize(symbol, name=str(name or ""))
        except DataError as exc:
            raise DataError(f"{prefix}：{exc}") from exc

        declared_market = item.get("market")
        if declared_market not in (None, ""):
            try:
                market = Market(str(declared_market))
            except ValueError as exc:
                allowed = "/".join(m.value for m in Market)
                raise DataError(
                    f"{prefix} market 非法：{declared_market!r}；可选 {allowed}"
                ) from exc
            if market is not instrument.market:
                raise DataError(
                    f"{prefix} 声明市场 {market.value} 与代码识别结果 "
                    f"{instrument.market.value} 不一致（{instrument.symbol}）"
                )

        declared_kind = item.get("kind")
        if declared_kind not in (None, ""):
            try:
                kind = InstrumentKind(str(declared_kind))
            except ValueError as exc:
                allowed = "/".join(k.value for k in InstrumentKind)
                raise DataError(
                    f"{prefix} kind 非法：{declared_kind!r}；可选 {allowed}"
                ) from exc
            if kind is not instrument.kind:
                raise DataError(
                    f"{prefix} 声明品种 {kind.value} 与代码识别结果 "
                    f"{instrument.kind.value} 不一致（{instrument.symbol}）"
                )

        if instrument.key in seen:
            continue  # 去重：同一 market:symbol 保留第一条
        seen[instrument.key] = instrument
        instruments.append(instrument)
    return instruments


def load_universe(path: str | Path, as_of: str = "") -> List[Instrument]:
    """读取 ``spec/universe/*.json``，返回去重校验后的 ``list[Instrument]``。

    ``as_of`` 给定时做 PIT 校验：选股池快照日晚于请求截止日 → :class:`DataError`。
    """
    target = Path(path).expanduser()
    if not target.is_file():
        raise DataError(f"选股池文件不存在：{target}")
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise DataError(f"选股池文件读取失败：{target}（{exc}）") from exc
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise DataError(
            f"选股池文件不是合法 JSON：{target}（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）"
        ) from exc
    return parse_universe(payload, as_of=as_of, source=str(target), raw_text=raw_text)
