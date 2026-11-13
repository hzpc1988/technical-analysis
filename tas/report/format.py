"""报告层 · 数字格式与 HTML 小部件（纯函数）。

所有段落都从这里取格式化函数，避免各段落各写一套，导致：
一是 NaN/None 泄漏成 ``nan``/``None`` 字样，二是各段落的涨跌颜色不一致。

约定（与 ``tas/report/API.md`` §2 一致）：

- 所有缺失值（``None`` / ``NaN`` / ``inf``）统一显示 ``—``（``DASH``）；
- 颜色只由 CSS class 表达（``up`` / ``down`` / ``flat``），**不内联颜色**；
- 动态文本一律经 :func:`esc`（``html.escape``）转义，防止注入。
"""
from __future__ import annotations

import html
import json
import math
import re
from typing import Any, Iterable, List, Sequence

#: 缺失值占位符。全报告层统一使用这一个字符，便于测试与肉眼识别。
DASH = "—"


class Html(str):
    """已构造好的安全 HTML 标记（str 子类）。

    报告层的 :func:`table` 会对普通字符串做转义；只有 :class:`Html` 单元格原样输出。
    只有本模块的 :func:`dir_chip` / :func:`badge` 等“文案固定 + 内容已转义”的组件
    才返回该类型，避免把未转义外部文本带进 HTML。
    """

#: ``class`` / ``kind`` 等“代码侧字符串”的安全化白名单：只允许字母数字、下划线、连字符。
_SAFE_CLASS_RE = re.compile(r"[^0-9A-Za-z_-]+")


# ---------------------------------------------------------------------------
# 基础：转义与数值归一
# ---------------------------------------------------------------------------
def esc(s: Any) -> str:
    """HTML 转义。``None`` 视为空串，避免正文里出现 “None”。"""
    if s is None:
        return ""
    return html.escape(str(s), quote=True)


def _num(x: Any) -> float | None:
    """转成有限浮点数；无法转换、布尔、NaN、inf 一律返回 ``None``（→ 显示 —）。"""
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        value = float(x)
    else:
        try:
            value = float(x)
        except (TypeError, ValueError):
            return None
    if not math.isfinite(value):
        return None
    return value


def is_missing(x: Any) -> bool:
    """是否应显示为 ``—``（None / NaN / inf / 不可转数值）。"""
    return _num(x) is None


def _digits(digits: int) -> int:
    try:
        return max(0, int(digits))
    except (TypeError, ValueError):
        return 2


def fmt_num(x: Any, digits: int = 2, dash: str = DASH) -> str:
    """定点数字：默认 2 位；缺失值返回 ``dash``（默认 —）。"""
    value = _num(x)
    if value is None:
        return dash
    return f"{value:.{_digits(digits)}f}"


def fmt_pct(x: Any, digits: int = 2, dash: str = DASH) -> str:
    """百分比：入参已是百分数（如 3.5 → ``3.50%``），缺失值 → —。"""
    value = _num(x)
    if value is None:
        return dash
    return f"{value:.{_digits(digits)}f}%"


def fmt_ratio(x: Any, digits: int = 2, dash: str = DASH) -> str:
    """比例：默认 2 位，不带后缀；缺失值 → —。"""
    return fmt_num(x, digits=digits, dash=dash)


def fmt_int(x: Any, dash: str = DASH) -> str:
    """整数格式（根数、周期、翻转次数等）；缺失值 → —。"""
    value = _num(x)
    if value is None:
        return dash
    return f"{int(round(value)):d}"


def fmt_signed(x: Any, dash: str = DASH) -> str:
    """带符号整数：+1 / 0 / −1（符号位只描述读数，不带方向颜色）。"""
    value = _num(x)
    if value is None:
        return dash
    return f"{int(round(value)):+d}"


def fmt_bool(x: Any, dash: str = DASH, *, yes: str = "是", no: str = "否") -> str:
    """布尔/可判真假值 → 是/否；``None`` → —。"""
    if x is None:
        return dash
    return yes if x else no


def fmt_text(value: Any, default: str = DASH) -> str:
    """文本取值：空串 / ``None`` → ``default``；其余转成字符串（调用方负责转义）。"""
    if value is None:
        return default
    text = str(value)
    return text if text.strip() else default


def compact_value(value: Any, max_chars: int = 160, dash: str = DASH) -> str:
    """把任意值压成一行短文本（通用兜底段落的 readings 预览用）。

    dict/list 用稳定 JSON（键排序）表示；超长截断并加省略号。返回值**未转义**，
    调用方必须再过 :func:`esc`。
    """
    if value is None:
        return dash
    if isinstance(value, str):
        text = value
    elif isinstance(value, bool):
        return "是" if value else "否"
    elif isinstance(value, (int, float)):
        return fmt_num(value)
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            text = str(value)
    text = text.replace("\n", " ").replace("\r", " ")
    limit = max(8, int(max_chars))
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


# ---------------------------------------------------------------------------
# HTML 小部件
# ---------------------------------------------------------------------------
def _safe_class(name: Any) -> str:
    """``class`` 片段白名单化，防止通过 class 属性注入。"""
    if not name:
        return ""
    return _SAFE_CLASS_RE.sub("-", str(name)).strip("-")


def dir_chip(direction: int) -> str:
    """方向小徽章：向上（红）/ 向下（绿）/ 无方向（灰）。

    只认契约里的 +1 / −1；其它值（含 0 与陌生值）一律「无方向」，不抛异常。
    只产出固定文案与固定 class，不拼接任何外部文本。
    """
    try:
        value = int(direction)
    except (TypeError, ValueError):
        value = 0
    if value == 1:
        return Html('<span class="chip up">向上</span>')
    if value == -1:
        return Html('<span class="chip down">向下</span>')
    return Html('<span class="chip flat">无方向</span>')


def badge(text: Any, kind: str = "") -> str:
    """通用徽章。``text`` 转义；``kind`` 白名单化后才进 class。"""
    safe_kind = _safe_class(kind)
    klass = f"badge badge-{safe_kind}" if safe_kind else "badge"
    return Html(f'<span class="{klass}">{esc(text)}</span>')


def _cell(value: Any) -> str:
    """表格单元格：Html 原样输出；文本转义；数值 2 位；None/NaN → —；布尔 → 是/否。"""
    if isinstance(value, Html):
        return str(value)
    if isinstance(value, str):
        return esc(value)
    if value is None:
        return DASH
    if isinstance(value, bool):
        return "是" if value else "否"
    number = _num(value)
    if number is not None:
        return fmt_num(number)
    try:
        float(value)  # 能转数值但非有限（NaN/inf）→ 缺失
        return DASH
    except (TypeError, ValueError):
        return esc(value)


def table(headers: Sequence[Any], rows: Iterable[Sequence[Any]], *, cls: str = "") -> str:
    """生成可横向滚动的数据表。

    - 表头与单元格全部转义；
    - 空表给一行 ``—``，不生成残缺 HTML；
    - 外层 ``.table-wrap`` 提供横向滚动（版面要求）。
    """
    header_list = list(headers)
    header_cells = "".join(f"<th>{esc(h)}</th>" for h in header_list)
    body_rows: List[str] = []
    for row in rows:
        cells = "".join(f"<td>{_cell(c)}</td>" for c in row)
        body_rows.append(f"<tr>{cells}</tr>")
    if not body_rows:
        colspan = max(1, len(header_list))
        body_rows.append(f'<tr><td class="dash" colspan="{colspan}">{DASH}</td></tr>')
    safe_cls = _safe_class(cls)
    klass = f"tbl {safe_cls}" if safe_cls else "tbl"
    body = "".join(body_rows)
    return (
        f'<div class="table-wrap"><table class="{klass}">'
        f"<thead><tr>{header_cells}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def kv_table(pairs: Iterable[Sequence[Any]]) -> str:
    """两列表（项目 / 值）的语义化快捷方式。"""
    return table(["项目", "值"], pairs, cls="tbl-kv")


__all__ = [
    "DASH",
    "Html",
    "esc",
    "is_missing",
    "fmt_num",
    "fmt_pct",
    "fmt_ratio",
    "fmt_int",
    "fmt_signed",
    "fmt_bool",
    "fmt_text",
    "compact_value",
    "dir_chip",
    "badge",
    "table",
    "kv_table",
]
