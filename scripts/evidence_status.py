"""把巨潮证据格状态翻译成不过度承诺的中文标签。"""
from __future__ import annotations

from collections import Counter
from typing import Iterable, Optional, Tuple


def summarize_evidence(
    statuses: Iterable[str],
    validation_consistent: Optional[bool] = None,
    *,
    validation_status: Optional[str] = None,
) -> Tuple[str, bool]:
    """返回（报告状态文本，是否含重述）。

    先用巨潮逐期取证；没有取证记录时才使用 TDX/东财全期双查结果。
    validation_status 可明确区分一致、差异、覆盖不完整；旧的布尔参数保留兼容。
    双查一致也只能称“同源双查一致”，不能冒充巨潮原文核验。
    """
    values = [str(value).strip().lower() for value in statuses if str(value or "").strip()]
    if not values:
        status = validation_status
        if status is None:
            if validation_consistent is True:
                status = "consistent"
            elif validation_consistent is False:
                status = "diff"
        if status == "consistent":
            return "同源双查一致（TDX/东财）", False
        if status == "diff":
            return "同源双查有差异（待巨潮核验）", False
        if status == "incomplete":
            return "同源双查覆盖不完整（待补历史）", False
        if status == "not_applicable":
            return "未做独立双查（财务来自东财回退）", False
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
