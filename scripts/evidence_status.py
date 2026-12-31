"""把巨潮证据格状态翻译成不过度承诺的中文标签。"""
from __future__ import annotations

from collections import Counter
from typing import Iterable, Tuple


def summarize_evidence(statuses: Iterable[str]) -> Tuple[str, bool]:
    """返回（报告状态文本，是否含重述）。无证据不再显示“一致”。"""
    values = [str(value).strip().lower() for value in statuses if str(value or "").strip()]
    if not values:
        return "未核验（无巨潮证据）", False
    counts = Counter(values)
    has_restated = bool(counts.get("restated"))
    if counts.get("diff"):
        return "巨潮证据：有差异", False
    if counts.get("missing") or counts.get("no_target"):
        return "巨潮证据：不完整", False
    if has_restated:
        return "巨潮证据：含重述口径", True
    if counts.get("ok") == len(values):
        return "巨潮证据：原值通过", False
    return "巨潮证据：状态未知", has_restated
