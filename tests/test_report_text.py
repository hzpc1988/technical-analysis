"""终端摘要测试：方向/力度/背离/均线多头，无评分与选股残留。"""
from __future__ import annotations

import re

from tas.report.text import MAX_TEXT_LINES, render_text
from test_report_html import make_candidate


def render(candidate):
    return render_text(candidate)


def test_core_lines():
    text = render(make_candidate())
    for needle in ("技术面分析摘要", "标的", "四层方向", "三组方向", "第2组（2倍组）", "共振", "背离", "均线多头", "力度要点", "降级提示"):
        assert needle in text, f"缺少：{needle}"
    assert len(text.splitlines()) <= MAX_TEXT_LINES


def test_no_score_or_selection():
    text = render(make_candidate())
    for banned in ("综合分", "排名", "技术状态分", "选股", "入选"):
        assert banned not in text


def test_synthetic_banner():
    text = render(make_candidate(synthetic=True))
    assert "合成数据" in text


def test_degraded_visible():
    text = render(make_candidate(degraded=["样本不足：测试"]))
    assert "测试" in text


def test_no_emoji():
    text = render(make_candidate())
    assert not re.search(r"[\U0001F300-\U0001FAFF]", text)
