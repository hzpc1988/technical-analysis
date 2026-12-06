"""触发词路由：用户说什么 → 跑哪条链路。

与 ``SKILL.md`` 的触发词表**必须一致**（`tests/test_triggers.py` 校验）。

路由原则：

1. **不猜**：认不出是什么就返回 ``unknown``，由 CLI 打印用法，不硬套一个分析；
2. **裸标的词**：一个词看起来像标的（代码/指数名/常用简称）→ 直接分析；
3. 选股触发词 → 最新行情选股（财务候选 + realtime_scan）；
"""
from __future__ import annotations

from typing import List, Sequence, Tuple

#: 分析触发词（后面必须跟标的）
ANALYZE_TRIGGERS = ("分析", "技术面分析", "看一下", "看下", "跑一下", "跑")

#: 选股触发词（默认最新行情）
SCREEN_TRIGGERS = (
    "选股", "选股票", "筛选股票", "挑选股票",
    "条件选股", "财务选股", "技术选股", "财务与技术选股",
)

#: 帮助/元信息触发词
HELP_TRIGGERS = ("帮助", "help", "--help", "-h", "用法", "怎么用")


def strip_punctuation(text: str) -> str:
    return text.strip().strip("，。！？、,.!?;；:：\"'“”‘’()（）[]【】 ")


def looks_like_instrument(token: str) -> bool:
    """判断“像不像一个标的”（不联网）。"""
    from .resolve import looks_like_instrument as _looks

    return _looks(strip_punctuation(token))


def route(argv: Sequence[str]) -> Tuple[str, List[str]]:
    """把命令行参数路由为 ``(intent, rest)``；intent ∈ {``analyze``, ``screen``, ``help``, ``unknown``}。"""
    args = [strip_punctuation(a) for a in argv if str(a).strip()]
    if not args:
        return "help", []
    head = args[0]
    tail = list(args[1:])

    if head in SCREEN_TRIGGERS:
        return "screen", tail
    if head in HELP_TRIGGERS:
        return "help", tail
    if head in ANALYZE_TRIGGERS:
        if tail:
            return "analyze", tail
        return "help", []
    if looks_like_instrument(head):
        return "analyze", args
    return "unknown", args


def describe_triggers() -> str:
    """给 SKILL.md / help 用的一行摘要。"""
    return "触发词：直接给标的 → 技术面分析；选股/选股票/条件选股等 → 最新行情选股；帮助 → 用法。"


__all__ = [
    "ANALYZE_TRIGGERS",
    "SCREEN_TRIGGERS",
    "HELP_TRIGGERS",
    "looks_like_instrument",
    "route",
    "describe_triggers",
]
