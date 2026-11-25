"""报告段落注册测试：内置段落齐全、幂等注册、通用兜底可用、无评分/选股段落。"""
from __future__ import annotations

import pytest

from tas.report.sections import builtin_section_ids, register_builtin_sections
from tas.report.base import SectionContext, render_section
from test_report_html import make_candidate


def test_builtin_sections_include_conditions():
    ids = builtin_section_ids()
    for expected in ("global.header", "global.verdict", "technical.summary", "technical.groups", "technical.alignment", "technical.divergence", "technical.evidence", "global.manifest", "global.disclaimer"):
        assert expected in ids, expected
    assert not any(item.startswith("screen") or item == "global.selection" for item in ids)


def test_idempotent_registration():
    first = register_builtin_sections()
    second = register_builtin_sections()
    assert first == second == []


def test_generic_fallback_renders():
    candidate = make_candidate()
    ctx = SectionContext(
        section_id="unknown.section",
        candidate=candidate,
        readings=candidate.dimensions["technical"].readings,
        options={},
    )
    html = render_section(ctx)
    assert "通用兜底" in html
    assert "评分" not in html
