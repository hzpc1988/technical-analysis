"""触发词路由：用户说什么 → 跑哪条链路。

与 ``SKILL.md`` 的触发词表**必须一致**（`tests/test_triggers.py` 校验）。
路由原则（沿用既有技能项目验证过的经验）：

1. **不猜**：认不出是什么就返回 ``unknown``，由 CLI 打印用法，不硬套一个分析；
2. **裸标的词**：一个词看起来像标的（代码/指数名/常用简称）→ 直接分析；
3. **筛选类词**：选股/筛选/扫描 → 先看是不是标的，再进管线；
4. 真命令（ls/git…）不会进本模块，这里只处理“用户对技能说的话”。
"""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

#: 选股/筛选触发词（与 SKILL.md 同步）
SCREEN_TRIGGERS = (
    "选股",
    "筛选",
    "筛选股票",
    "选股器",
    "技术面选股",
    "选股分析",
    "帮我选股",
    "筛一下",
)

#: 扫描（多标的读数，不做筛选结论）触发词
SCAN_TRIGGERS = ("扫描", "批量读数", "看一批", "扫一下")

#: 分析触发词（后面必须跟标的）
ANALYZE_TRIGGERS = ("分析", "技术面分析", "看一下", "看下", "跑一下", "跑")

#: 帮助/元信息触发词
HELP_TRIGGERS = ("帮助", "help", "--help", "-h", "用法", "怎么用")


def strip_punctuation(text: str) -> str:
    return text.strip().strip("，。！？、,.!?;；:：\"'“”‘’()（）[]【】 ")


def looks_like_instrument(token: str) -> bool:
    """判断“像不像一个标的”（不联网）。

    本地可解析的代码/别名、纯中文词、字母数字代码视为标的；
    解析器缺失或口头语（帮助/选股…）视为“不像”。
    """
    from .resolve import looks_like_instrument as _looks

    return _looks(strip_punctuation(token))


def route(argv: Sequence[str]) -> Tuple[str, List[str]]:
    """把命令行参数路由为 ``(intent, rest)``。

    intent ∈ {``analyze``, ``screen``, ``scan``, ``help``, ``unknown``}
    """
    args = [strip_punctuation(a) for a in argv if str(a).strip()]
    if not args:
        return "help", []
    head = args[0]
    tail = list(args[1:])

    if head in HELP_TRIGGERS:
        return "help", tail
    if head in SCREEN_TRIGGERS:
        return "screen", tail
    if head in SCAN_TRIGGERS:
        return "scan", tail
    if head in ANALYZE_TRIGGERS:
        if tail:
            return "analyze", tail
        return "help", []
    if looks_like_instrument(head):
        return "analyze", args
    return "unknown", args


def describe_triggers() -> str:
    """给 SKILL.md / help 用的一行摘要。"""
    return (
        "触发词："
        + " / ".join(SCREEN_TRIGGERS[:4])
        + " → 选股；"
        + " / ".join(SCAN_TRIGGERS[:2])
        + " → 扫描；直接给标的（如 600519、沪深300、AAPL）→ 分析。"
    )


__all__ = [
    "SCREEN_TRIGGERS",
    "SCAN_TRIGGERS",
    "ANALYZE_TRIGGERS",
    "HELP_TRIGGERS",
    "looks_like_instrument",
    "route",
    "describe_triggers",
]
