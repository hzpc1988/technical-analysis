"""报告层 · 单文件 HTML 测试（离线、确定性）。

覆盖：单标的 / 选股结果两形态、``<meta charset="utf-8">``、内联样式、
**无任何 http(s) 外部资源**、合成数据横幅、降级框、注入转义、
固定 ``generated_at`` 两次生成字节一致、体积上限。
不依赖 engine/data/pipeline。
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
    RunManifest,
    ScreenResult,
)
from tas.report import render_report
from tas.report.html import MAX_COMPACT_CARDS, MAX_SINGLE_REPORT_BYTES

LEVELS = ("分型", "笔", "段", "势")
PERIODS = {"分型": 1, "笔": 4, "段": 16, "势": 64}
GENERATED_AT = "2026-11-13T12:00:00"
SPEC = {"spec_id": "technical-default", "spec_version": 1, "params": {}}


# ---------------------------------------------------------------------------
# 伪造数据（只用契约层对象）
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
        "perm": "F>M>S" if direction > 0 else "S>M>F",
        "state": "F>M>S·向上" if direction > 0 else "S>M>F·向下",
        "dev": 10.5,
        "sum_dev": 31.5,
        "mean_dev": 5.25,
        "window": 6,
        "momentum": "增强",
        "bars_since_flip": 3,
        "flips": 12,
        "valid": True,
    }


def make_segment(level: str, *, is_current: bool = False) -> dict:
    return {
        "level": level,
        "direction": 1,
        "start_pos": 0,
        "end_pos": 20,
        "start_date": "2026-06-01",
        "end_date": "2026-07-10",
        "bars": 20,
        "label": "F>M>S·向上",
        "change_pct": 5.2,
        "dev_last": 2.5,
        "sum_dev": 74.0,
        "mean_dev": 3.1,
        "mean_dev_rel": 0.031,
        "is_current": is_current,
    }


def make_strength_reading(level: str) -> dict:
    return {
        "level": level,
        "direction": 1,
        "power": 0.12,
        "power_prev_same": 0.1,
        "ratio_prev_same": 1.2,
        "power_prev_opposite": 0.08,
        "ratio_prev_opposite": 0.8,
        "momentum": "增强",
        "state": "强",
        "flags": ["基线占位"],
        "spec_version": "strength-default@1",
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
            "levels": {level: make_strength_reading(level) for level in LEVELS},
            "resonance": "四项同向",
            "resonance_dir": 1,
            "alignment_with_shi": 4,
            "composite": 68.3,
            "spec_version": "strength-default@1",
            "notes": [],
        },
        "segments": {
            level: [make_segment(level), make_segment(level, is_current=True)]
            for level in LEVELS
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
        "ma_alignment": {
            "directions": ["bull"],
            "levels": {
                "JX_32N": {"base": 32, "direction": "bull", "active": True, "status": "ok", "ma1": 110.0, "ma2": 105.0, "ma4": 100.0, "slow_ref": 99.0, "continuous_fast": True, "continuous_mid": True, "slow_ok": True},
                "JX_64N": {"base": 64, "direction": "bull", "active": False, "status": "no_cross", "ma1": 108.0, "ma2": 104.0, "ma4": 101.0, "slow_ref": None, "continuous_fast": True, "continuous_mid": True, "slow_ok": False},
                "JX_128N": {"base": 128, "direction": "bull", "active": False, "status": "no_signal", "continuous_fast": False, "continuous_mid": False},
                "JX_256N": {"base": 256, "direction": "bull", "active": False, "status": "insufficient"},
            },
            "active": ["JX_32N"],
            "any": True,
            "warmup_bars": {"32": 128, "64": 256, "128": 512, "256": 1024},
            "config": {"bases": [32, 64, 128, 256], "directions": ["bull"], "rel_eps": 1e-12, "fingerprint": "ma123"},
            "degraded": [],
        },
        "divergences": {
            "direction": "both",
            "levels": {
                "DBL_1N": {"direction": "bottom", "child_group": "1N", "parent_group": "4N", "active": False, "child_sum_dev": -3.2, "prior_extreme": -8.1, "bars_since_parent_extreme": 12, "bars_since_parent_flip": 40, "reference_dev_active": False, "status": "no_divergence", "events": []},
                "DBL_2N": {"direction": "bottom", "child_group": "2N", "parent_group": "8N", "active": True, "child_sum_dev": -2.1, "prior_extreme": -6.4, "bars_since_parent_extreme": 18, "bars_since_parent_flip": 55, "reference_dev_active": True, "status": "ok", "events": [{"bar": 1499, "date": "2026-11-12"}]},
                "DBL_4N": {"direction": "bottom", "child_group": "4N", "parent_group": "16N", "active": False, "status": "no_divergence"},
                "DBL_8N": {"direction": "bottom", "child_group": "8N", "parent_group": "32N", "active": False, "status": "no_divergence"},
                "DBL_16N": {"direction": "bottom", "child_group": "16N", "parent_group": "64N", "active": False, "status": "insufficient"},
                "TOP_1N": {"direction": "top", "child_group": "1N", "parent_group": "4N", "active": False, "status": "no_divergence"},
                "TOP_2N": {"direction": "top", "child_group": "2N", "parent_group": "8N", "active": False, "status": "no_divergence"},
                "TOP_4N": {"direction": "top", "child_group": "4N", "parent_group": "16N", "active": False, "status": "no_divergence"},
                "TOP_8N": {"direction": "top", "child_group": "8N", "parent_group": "32N", "active": False, "status": "no_divergence"},
                "TOP_16N": {"direction": "top", "child_group": "16N", "parent_group": "64N", "active": False, "status": "insufficient"},
            },
            "active": ["DBL_2N"],
            "any": True,
            "warmup_bars": {"1N": 4, "2N": 8, "4N": 16, "8N": 32, "16N": 64, "32N": 128, "64N": 256},
            "degraded": [],
            "config": {"directions": ["bottom", "top"], "compare": "sum", "numerical": "compensated", "levels": [], "top_levels": [], "include_dev_reference": True, "fingerprint": "abc123"},
            "assumptions": ["XXX=方向（±2↔±1）", "MA1=快线 F", "SUM_DEV=离差和"],
        },
    }


def make_dimension(
    *,
    status: DimensionStatus = DimensionStatus.OK,
    degraded: list | None = None,
    evidence: list | None = None,
) -> DimensionResult:
    return DimensionResult(
        dimension="technical",
        version="0.1.0",
        status=status,
        as_of="2026-11-12",
        score=72.5,
        factors={"resonance": 0.9},
        readings=make_readings(),
        evidence=["四层方向四项同向，段与势均向上。"] if evidence is None else evidence,
        degraded=list(degraded or []),
        meta={
            "report_sections": [
                "technical.summary",
                "technical.ma",
                "technical.alignment",
                "technical.levels",
                "technical.strength",
                "technical.divergence",
                "technical.segments",
                "technical.evidence",
            ]
        },
    )


def make_instrument(symbol: str = "sh600519", name: str = "贵州茅台") -> Instrument:
    return Instrument(symbol, Market.CN, InstrumentKind.STOCK, name)


def make_candidate(
    *,
    synthetic: bool = False,
    dimension: DimensionResult | None = None,
    symbol: str = "sh600519",
    name: str = "贵州茅台",
) -> Candidate:
    return Candidate(
        instrument=make_instrument(symbol, name),
        dimensions={"technical": dimension if dimension is not None else make_dimension()},
        score=72.5,
        rank=1,
        meta={"data_synthetic": True} if synthetic else {},
    )


def make_manifest() -> RunManifest:
    return RunManifest(
        run_id="run-20261113T120000-abcdef",
        started_at="2026-11-13T12:00:00",
        finished_at="2026-11-13T12:00:05",
        as_of="2026-11-12",
        skill_version="1.0.0",
        contract_version=1,
        spec_id="technical-default",
        spec_version=1,
        dimension_versions={"technical": "0.1.0"},
        data_sources=("synthetic",),
        code_fingerprint="0123456789abcdef0123456789abcdef",
        data_fingerprint="fedcba9876543210fedcba9876543210",
        degraded=("样本不足：势层窗口不足 1024 根",),
        notes=("离线测试清单",),
    )


def make_candidates(count: int, *, synthetic: bool = False) -> list[Candidate]:
    dimension = make_dimension()
    return [
        Candidate(
            instrument=make_instrument(f"sh6000{index:02d}", f"测试标的{index}"),
            dimensions={"technical": dimension},
            score=70.0 + index,
            rank=index + 1,
            meta={"data_synthetic": True} if synthetic else {},
        )
        for index in range(count)
    ]


def make_screen_result(count: int = 12) -> ScreenResult:
    return ScreenResult(
        spec_id="technical-default",
        spec_version=1,
        as_of="2026-11-12",
        universe_size=120,
        analyzed=80,
        selected=make_candidates(count),
        rejected=[{"symbol": "sh600999", "reason": "样本不足"} for _ in range(3)],
        degraded=["样本不足：3 个标的势层数据不足"],
        manifest=make_manifest(),
    )


def _render(tmp_path, items, **kwargs):
    kwargs.setdefault("generated_at", GENERATED_AT)
    kwargs.setdefault("spec", SPEC)
    path = tmp_path / "report.html"
    returned = render_report(items, path, **kwargs)
    assert returned == path
    assert path.is_file()
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 单标的报告
# ---------------------------------------------------------------------------
class TestSingleReport:
    def test_file_created_with_parent_dirs(self, tmp_path):
        path = tmp_path / "nested" / "deeper" / "report.html"
        returned = render_report(
            make_candidate(), path, manifest=make_manifest(), generated_at=GENERATED_AT
        )
        assert returned == path
        assert path.is_file()
        assert path.stat().st_size > 0

    def test_single_file_skeleton(self, tmp_path):
        html = _render(tmp_path, make_candidate(), manifest=make_manifest())
        assert html.startswith("<!DOCTYPE html>")
        assert '<meta charset="utf-8">' in html
        assert "<style>" in html and "</style>" in html
        assert "<title>" in html and "</title>" in html
        assert "lang=\"zh-CN\"" in html

    def test_title_contains_skill_name_and_date(self, tmp_path):
        html = _render(tmp_path, make_candidate(), manifest=make_manifest())
        title = re.search(r"<title>(.*?)</title>", html, re.S)
        assert title is not None
        title_text = title.group(1)
        assert "TAS" in title_text
        assert "2026-11-13" in title_text
        assert "贵州茅台" in title_text

    def test_no_external_resources(self, tmp_path):
        html = _render(tmp_path, make_candidate(), manifest=make_manifest())
        for needle in ("http://", "https://", "<link", "src=", "@import", "javascript:"):
            assert needle not in html.lower(), f"报告含外部资源引用：{needle}"

    def test_no_script_tag(self, tmp_path):
        html = _render(tmp_path, make_candidate(), manifest=make_manifest())
        assert "<script" not in html.lower()

    def test_contains_expected_sections(self, tmp_path):
        html = _render(tmp_path, make_candidate(), manifest=make_manifest())
        for needle in (
            "技术面分析报告",
            "结论摘要",
            "技术面总览",
            "均线读数",
            "均线多头条件",
            "四级方向与离差",
            "力度比较",
            "力度比较 · 背离",
            "最近 8 类区间",
            "证据与降级",
            "运行清单",
            "口径与免责",
            "不构成任何投资建议",
        ):
            assert needle in html, f"报告缺少段落：{needle}"

    def test_manifest_versions_and_fingerprint(self, tmp_path):
        html = _render(tmp_path, make_candidate(), manifest=make_manifest())
        assert "run-20261113T120000-abcdef" in html
        assert "技术版本" not in html  # 没有编造的字段
        assert "1.0.0" in html
        assert "0123456789abcdef" in html

    def test_synthetic_banner_visible(self, tmp_path):
        html = _render(tmp_path, make_candidate(synthetic=True), manifest=make_manifest())
        assert "合成数据" in html
        assert "不代表真实行情" in html

    def test_degraded_box_visible(self, tmp_path):
        dimension = make_dimension(
            status=DimensionStatus.DEGRADED,
            degraded=["样本不足：势层仅 600 根，需要 1024 根。"],
        )
        html = _render(
            tmp_path,
            make_candidate(dimension=dimension),
            manifest=make_manifest(),
        )
        assert "数据降级提示" in html
        assert "样本不足：势层仅 600 根" in html
        assert "运行降级项" in html  # 清单里的降级也要可见

    def test_script_injection_is_escaped(self, tmp_path):
        candidate = make_candidate(name='<script>alert("x")</script>')
        html = _render(tmp_path, candidate, manifest=make_manifest())
        assert "<script" not in html.lower()
        assert "&lt;script&gt;" in html

    def test_deterministic_bytes(self, tmp_path):
        candidate = make_candidate(synthetic=True)
        manifest = make_manifest()
        first = tmp_path / "a.html"
        second = tmp_path / "b.html"
        render_report(candidate, first, manifest=manifest, spec=SPEC, generated_at=GENERATED_AT)
        render_report(candidate, second, manifest=manifest, spec=SPEC, generated_at=GENERATED_AT)
        assert first.read_bytes() == second.read_bytes()

        # 同一路径重复生成也一致
        first_before = first.read_bytes()
        render_report(candidate, first, manifest=manifest, spec=SPEC, generated_at=GENERATED_AT)
        assert first.read_bytes() == first_before

    def test_size_under_limit(self, tmp_path):
        html = _render(tmp_path, make_candidate(), manifest=make_manifest())
        size = len(html.encode("utf-8"))
        assert size < MAX_SINGLE_REPORT_BYTES
        assert MAX_SINGLE_REPORT_BYTES == 300 * 1024

    def test_custom_title_override(self, tmp_path):
        html = _render(tmp_path, make_candidate(), title="自定义报告标题")
        assert "<title>TAS 自定义报告标题 · 2026-11-13</title>" in html

    def test_no_technical_dimension_does_not_crash(self, tmp_path):
        candidate = Candidate(
            instrument=make_instrument(), dimensions={}, score=None, rank=None
        )
        html = _render(tmp_path, candidate, manifest=make_manifest())
        assert "技术面分析报告" in html
        assert "—" in html
        assert "<script" not in html.lower()

    def test_unknown_dimension_section_uses_generic_fallback(self, tmp_path):
        candidate = make_candidate()
        candidate.dimensions["fundamental"] = DimensionResult(
            dimension="fundamental",
            version="0.1.0",
            status=DimensionStatus.UNSUPPORTED,
            evidence=["基本面维度尚未实现，不参与评分。"],
            degraded=["planned：等待数据能力接入"],
            meta={"report_sections": ["fundamental.summary"]},
        )
        html = _render(tmp_path, candidate, manifest=make_manifest())
        assert "无专用渲染器" in html
        assert "基本面维度尚未实现" in html
        assert "未实现" in html

    def test_invalid_items_raise_type_error(self, tmp_path):
        with pytest.raises(TypeError):
            render_report("不是候选", tmp_path / "x.html")
        with pytest.raises(TypeError):
            render_report([object()], tmp_path / "y.html")

    def test_generated_at_visible(self, tmp_path):
        html = _render(tmp_path, make_candidate())
        assert GENERATED_AT in html


# ---------------------------------------------------------------------------
# 选股结果报告
# ---------------------------------------------------------------------------
class TestScreenReport:
    def test_screen_result_rendered(self, tmp_path):
        screen = make_screen_result(12)
        html = _render(tmp_path, screen)
        assert "技术面选股结果" in html
        assert "选中清单" in html
        for header in ("排名", "代码", "名称", "分数", "分型", "笔", "段", "势", "力度状态", "证据摘要"):
            assert header in html
        assert "样本 120" in html
        assert "入选 12" in html

    def test_compact_cards_capped_at_ten(self, tmp_path):
        html = _render(tmp_path, make_screen_result(12))
        assert html.count('class="rpt-card"') == MAX_COMPACT_CARDS
        assert MAX_COMPACT_CARDS == 10
        assert "其余 2 个" in html

    def test_csv_path_hint_visible(self, tmp_path):
        html = _render(
            tmp_path,
            make_screen_result(12),
            csv_path="reports/selected.csv",
        )
        assert "CSV 明细路径" in html
        assert "reports/selected.csv" in html

    def test_default_csv_hint_is_relative(self, tmp_path):
        html = _render(tmp_path, make_screen_result(3))
        assert "CSV 明细路径" in html
        assert "selected.csv（与本报告同目录）" in html
        # 不嵌入报告输出目录的绝对路径，保证确定性
        assert str(tmp_path) not in html

    def test_fewer_than_ten_generates_all_cards(self, tmp_path):
        html = _render(tmp_path, make_screen_result(4))
        assert html.count('class="rpt-card"') == 4
        assert "其余" not in html

    def test_list_of_candidates_rendered_as_screen(self, tmp_path):
        candidates = make_candidates(3)
        html = _render(tmp_path, candidates, manifest=make_manifest())
        assert "技术面选股结果" in html
        assert "选中清单" in html
        assert html.count('class="rpt-card"') == 3

    def test_empty_list_renders_without_crash(self, tmp_path):
        html = _render(tmp_path, [], manifest=make_manifest())
        assert "技术面选股结果" in html
        assert "无入选标的" in html
        assert "<script" not in html.lower()

    def test_screen_degraded_visible(self, tmp_path):
        html = _render(tmp_path, make_screen_result(3))
        assert "数据降级提示" in html
        assert "样本不足：3 个标的势层数据不足" in html

    def test_screen_synthetic_banner(self, tmp_path):
        screen = ScreenResult(
            spec_id="technical-default",
            spec_version=1,
            as_of="2026-11-12",
            universe_size=3,
            analyzed=3,
            selected=make_candidates(3, synthetic=True),
        )
        html = _render(tmp_path, screen)
        assert "合成数据" in html
        assert "3 个标的为合成/演示数据" in html

    def test_screen_uses_manifest_from_result(self, tmp_path):
        html = _render(tmp_path, make_screen_result(2))
        assert "run-20261113T120000-abcdef" in html

    def test_screen_no_external_resources(self, tmp_path):
        html = _render(tmp_path, make_screen_result(12))
        for needle in ("http://", "https://", "<link", "src=", "@import"):
            assert needle not in html.lower()

    def test_screen_script_injection_escaped(self, tmp_path):
        screen = make_screen_result(2)
        screen.selected[0].instrument = make_instrument(
            "sh600001", '<script>alert("screen")</script>'
        )
        html = _render(tmp_path, screen)
        assert "<script" not in html.lower()
        assert "&lt;script&gt;" in html
