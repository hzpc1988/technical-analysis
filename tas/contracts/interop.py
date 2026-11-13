"""契约层 · JSON 互操作：所有对外输出（结果、清单、跨技能交换）的唯一序列化出口。

设计原则：

1. **NaN / inf → null**。JSON 没有 NaN；让下游拿到 ``null`` 比拿到 ``NaN`` 字面量安全。
2. **dataclass / Enum / numpy / pandas 统一降级**。报告层与外部技能不接触 Python 对象。
3. **确定性**。同一对象两次序列化字节一致（字段顺序 = dataclass 定义顺序）。
4. **兜底不崩**。未知对象转字符串；但**已知类型绝不悄悄丢失字段**。
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Dict, Optional, Union

import numpy as np
import pandas as pd


def _scalar(value: Any) -> Any:
    """Python/NumPy 标量归一化；浮点非有限值一律 None。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    return value


def to_jsonable(obj: Any) -> Any:
    """递归转换为可 JSON 化对象。见模块 docstring 的四条原则。"""
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, float):
        return _scalar(obj)
    if isinstance(obj, enum.Enum):
        return to_jsonable(obj.value)
    if isinstance(obj, np.generic):
        return to_jsonable(obj.item())
    if isinstance(obj, np.ndarray):
        return [to_jsonable(v) for v in obj.tolist()]
    if isinstance(obj, pd.Timestamp):
        return obj.isoformat()
    if isinstance(obj, (dt.datetime, dt.date)):
        return obj.isoformat()
    if isinstance(obj, pd.Series):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, pd.DataFrame):
        return [to_jsonable(rec) for rec in obj.to_dict(orient="records")]
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in obj]
    return str(obj)


def dumps(obj: Any, *, indent: Optional[int] = None, sort_keys: bool = False) -> str:
    """序列化为 JSON 文本（UTF-8 中文不转义、禁止 NaN 字面量）。"""
    return json.dumps(
        to_jsonable(obj),
        ensure_ascii=False,
        allow_nan=False,
        indent=indent,
        sort_keys=sort_keys,
    )


def dump(obj: Any, path: Union[str, Path], *, indent: Optional[int] = 2) -> Path:
    """写 JSON 文件；父目录自动创建。返回实际路径。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dumps(obj, indent=indent) + "\n", encoding="utf-8")
    return target


def load(path: Union[str, Path]) -> Any:
    """读 JSON 文件。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Union[str, Path]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_json(obj: Any) -> str:
    """稳定哈希：用于数据指纹 / 规格指纹 / 结果指纹。"""
    return sha256_text(dumps(obj, sort_keys=True))


def write_bundle(obj: Any, outdir: Union[str, Path], stem: str) -> Path:
    """跨技能交换落盘约定：``<outdir>/<stem>.json``。

    其它分析技能（基本面/基金指数/资金面）读同一个 ``stem`` 命名空间即可组合，
    不必 import 本技能的 Python 代码——**JSON 契约是第一互操作面**。
    """
    return dump(obj, Path(outdir) / f"{stem}.json")


__all__ = [
    "to_jsonable",
    "dumps",
    "dump",
    "load",
    "sha256_text",
    "sha256_file",
    "sha256_json",
    "write_bundle",
]
