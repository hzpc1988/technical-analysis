"""报告层 · 终端摘要测试（离线，不依赖 engine/data/pipeline）。

覆盖 ``render_text``：标的/截止日、综合分、四层方向、共振、段/势力度状态与
同向力度比、关键证据 3–5 条、降级提示必须可见、≤ 40 行、无 emoji、确定性。
"""
from __future__ import annotations

import re

import pytest

from tas.contracts import (
    Candidate,
    DimensionResult,
    DimensionStatus,
    Instrument,
    InstrumentKind,
    Market,
)
from tas.report import render_text
from tas.report.text import MAX_EVIDENCE_LINES, MAX_TEXT_LINES

LEVELS = ("分型", "笔", "段", "势")
PERIODS = {"分型": 1, "笔": 4, "段": 16, "势": 64}

#: emoji / 符号区（终端摘要禁止出现）。
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")


# ---------------------------------------------------------------------------
# 伪造数据
# ---------------------------------------------------------------------------
def make_level_reading(level: str, direction: int = 1) -> dict:
    return {
        "level": level,
        "p": PERIODS[level],
        "f": 110.0,
        "m": 105.0,
        "s": 100.0,
        "b": direction,
        "c": direction,
        "a": 1,
        "direction": direction,
        "perm": "F>M>S",
        "state": "F>M>S·向上",
        "dev": 10.5,
        "sum_dev": 31.5,
        "mean_dev": 5.25,
        "window": 6,
        "momentum": "增强",
        "bars_since_flip": 3,
        "flips": 12,
        "valid": True,
    }


def make_readings() -> dict:
    return {
        "group_set": "第1组",
        "N": 1.0,
        "spec_id": "technical-default",
        "spec_version": 1,
        "levels": {level: make_level_reading(level) for level in LEVELS},
        "strength": {
            "as_of": "2026-11-12",
            "group_set": "第1组",
            "levels": {
                level: {
                    "level": level,
                    "direction": 1,
                    "power": 0.12,
                    "power_prev_same": 0.1,
                    "ratio_prev_same": 1.2,
                    "power_prev_opposite": 0.08,
                    "ratio_prev_opposite": 0.8,
                    "momentum": "增强",
                    "state": "强",
                    "flags": [],
                    "spec_version": "strength-default@1",
                }
                for level in LEVELS
            },
            "resonance": "四项同向",
            "resonance_dir": 1,
            "alignment_with_shi": 4,
            "composite": 68.3,
            "spec_version": "strength-default@1",
            "notes": [],
        },
        "bars": {
            "count": 1500,
            "first_date": "2020-01-02",
            "last_date": "2026-11-12",
            "source": "synthetic",
            "adjust": "qfq",
            "as_of": "2026-11-12",
        },
        "alignment": {"with_shi": 4, "all_up": True, "all_down": False},
    }


def make_dimension(
    *,
    status: DimensionStatus = DimensionStatus.OK,
    degraded: list | None = None,
    evidence: list | None = None,
    score: float = 72.5,
) -> DimensionResult:
    return DimensionResult(
        dimension="technical",
        version="0.1.0",
        status=status,
        as_of="2026-11-12",
        score=score,
        readings=make_readings(),
        evidence=["四层方向四项同向，段与势均向上。"] if evidence is None else evidence,
        degraded=list(degraded or []),
        meta={},
    )


def make_candidate(
    *,
    synthetic: bool = False,
    dimension: DimensionResult | None = None,
    score: float | None = 72.5,
    rank: int | None = 1,
    dimensions: dict | None = None,
) -> Candidate:
    if dimensions is None:
        dimensions = {"technical": dimension if dimension is not None else make_dimension()}
    return Candidate(
        instrument=Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台"),
        dimensions=dimensions,
        score=score,
        rank=rank,
        meta={"data_synthetic": True} if synthetic else {},
    )


def render(candidate: Candidate) -> str:
    return render_text(candidate)


# ---------------------------------------------------------------------------
# 内容
# ---------------------------------------------------------------------------
class TestRenderTextContent:
    def test_returns_text_with_newline(self):
        text = render(make_candidate())
        assert isinstance(text, str)
        assert text.endswith("\n")

    def test_first_line_is_skill_name(self):
        text = render(make_candidate())
        assert text.splitlines()[0] == "TAS 技术面分析摘要"

    def test_contains_instrument_and_cutoff(self):
        text = render(make_candidate())
        assert "贵州茅台(sh600519)" in text
        assert "2026-11-12" in text

    def test_contains_score_and_rank(self):
        text = render(make_candidate())
        assert "72.50" in text
        assert "第 1 名" in text

    def test_contains_four_level_directions(self):
        text = render(make_candidate())
        for level in LEVELS:
            assert level in text
        assert "向上" in text

    def test_contains_resonance(self):
        text = render(make_candidate())
        assert "共振" in text
        assert "四项同向" in text

    def test_contains_strength_state_and_ratio(self):
        text = render(make_candidate())
        assert "力度要点" in text
        assert "同向比 1.20" in text
        assert "状态 强" in text
        assert "段" in text and "势" in text

    def test_contains_evidence(self):
        text = render(make_candidate())
        assert "关键证据" in text
        assert "四层方向四项同向" in text

    def test_contains_caliber_and_disclaimer(self):
        text = render(make_candidate())
        assert "口径" in text
        assert "不构成投资建议" in text
        assert "standard" not in text.lower()  # 没有编造的英文口径

    def test_no_forbidden_advice_wording(self):
        text = render(make_candidate())
        for forbidden in ("买入", "卖出", "目标价", "看涨", "看跌", "预计收益", "回测收益"):
            assert forbidden not in text, f"终端摘要出现建议措辞：{forbidden}"

    def test_no_ansi_escape(self):
        text = render(make_candidate())
        assert "\x1b[" not in text


# ---------------------------------------------------------------------------
# 降级 / 合成数据 / 缺失数据
# ---------------------------------------------------------------------------
class TestRenderTextDegraded:
    def test_degraded_hint_visible(self):
        dimension = make_dimension(
            status=DimensionStatus.DEGRADED,
            degraded=["样本不足：势层仅 600 根，需要 1024 根。"],
        )
        text = render(make_candidate(dimension=dimension))
        assert "降级" in text
        assert "样本不足" in text
        assert "1024" in text

    def test_no_degraded_shows_none(self):
        text = render(make_candidate())
        assert "降级提示" in text
        assert re.search(r"降级提示\s*:\s*无", text) is not None

    def test_synthetic_hint_visible(self):
        text = render(make_candidate(synthetic=True))
        assert "合成数据" in text
        assert "不代表真实行情" in text

    def test_missing_technical_dimension_no_crash(self):
        text = render(make_candidate(dimensions={}, score=None, rank=None))
        assert text.startswith("TAS 技术面分析摘要")
        assert "—" in text
        assert len(text.splitlines()) <= MAX_TEXT_LINES

    def test_score_not_shown_for_single_analysis(self):
        # 单标的分析不展示评分；维度分不再回退成“综合分”
        dimension = make_dimension(score=61.5)
        text = render(make_candidate(dimension=dimension, score=None, rank=None))
        assert "61.50" not in text
        assert "综合分" not in text
        assert "底背离" in text
        assert "均线多头" in text

    def test_degraded_items_capped(self):
        dimension = make_dimension(
            status=DimensionStatus.DEGRADED,
            degraded=[f"降级项 {index}：样本不足" for index in range(10)],
        )
        text = render(make_candidate(dimension=dimension))
        # 10 条 degraded + 1 条“维度状态：降级”汇总 = 11 项
        assert "等共 11 项降级" in text


# ---------------------------------------------------------------------------
# 版面约束
# ---------------------------------------------------------------------------
class TestRenderTextLayout:
    def test_line_count_under_forty(self):
        text = render(make_candidate())
        assert len(text.splitlines()) <= MAX_TEXT_LINES
        assert MAX_TEXT_LINES == 40

    def test_no_emoji(self):
        text = render(make_candidate(synthetic=True))
        match = _EMOJI_RE.search(text)
        assert match is None, f"终端摘要含 emoji：{match.group(0)!r}"

    def test_evidence_capped_at_five(self):
        evidence = [f"证据 {index}：四层方向与力度读数的说明文字。" for index in range(20)]
        text = render(make_candidate(dimension=make_dimension(evidence=evidence)))
        assert f"终端只展示前 {MAX_EVIDENCE_LINES} 条" in text
        assert len(text.splitlines()) <= MAX_TEXT_LINES

    def test_very_long_evidence_does_not_break_layout(self):
        evidence = ["很长" * 500 for _ in range(20)]
        text = render(make_candidate(dimension=make_dimension(evidence=evidence)))
        assert len(text.splitlines()) <= MAX_TEXT_LINES
        for line in text.splitlines():
            assert len(line) <= 600

    def test_deterministic(self):
        candidate = make_candidate(synthetic=True)
        assert render(candidate) == render(candidate)


if __name__ == "__main__":  # pragma: no cover - 手工调试入口
    print(render(make_candidate()))
