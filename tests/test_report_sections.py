"""报告层 · 段落渲染 / 注册表 / 通用兜底测试（离线）。

覆盖：内置段落对伪造 readings 的渲染、缺字段不崩（显示 —）、
未注册 section_id 走通用兜底、坏渲染器只降级该段、注册幂等。
不依赖 engine/data/pipeline。
"""
from __future__ import annotations

import pytest

from tas.contracts import (
    Candidate,
    DimensionResult,
    DimensionStatus,
    Instrument,
    InstrumentKind,
    Market,
    RunManifest,
)
from tas.registry import REPORT_SECTIONS
from tas.report.base import (
    GENERIC_SECTION_ID,
    GenericSectionRenderer,
    SectionContext,
    SectionRenderer,
    register_section,
    render_section,
    resolve_renderer,
)
from tas.report.sections import (
    BUILTIN_SECTION_RENDERERS,
    DEFAULT_TECHNICAL_SECTIONS,
    builtin_section_ids,
    register_builtin_sections,
)

LEVELS = ("分型", "笔", "段", "势")
PERIODS = {"分型": 1, "笔": 4, "段": 16, "势": 64}
SECTIONS = tuple(builtin_section_ids())


# ---------------------------------------------------------------------------
# 伪造数据（只依赖契约层，不依赖 engine/data/pipeline）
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


def make_strength_reading(level: str, *, direction: int = 1, state: str = "强") -> dict:
    return {
        "level": level,
        "direction": direction,
        "power": 0.12,
        "power_prev_same": 0.1,
        "ratio_prev_same": 1.2,
        "power_prev_opposite": 0.08,
        "ratio_prev_opposite": 0.8,
        "momentum": "增强",
        "state": state,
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
            "notes": ["阈值基线占位"],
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
    }


def make_dimension(
    *,
    status: DimensionStatus = DimensionStatus.OK,
    degraded: list | None = None,
    readings: dict | None = None,
    evidence: list | None = None,
    dimension: str = "technical",
    score: float = 72.5,
    factors: dict | None = None,
) -> DimensionResult:
    return DimensionResult(
        dimension=dimension,
        version="0.1.0",
        status=status,
        as_of="2026-11-12",
        score=score,
        factors={"resonance": 0.9, "shi_direction": 0.8} if factors is None else dict(factors),
        readings=make_readings() if readings is None else readings,
        evidence=["四层方向四项同向，段与势均向上。"] if evidence is None else evidence,
        degraded=list(degraded or []),
        meta={
            "report_sections": list(DEFAULT_TECHNICAL_SECTIONS),
            "display_name": "技术面",
        },
        signals=[],
    )


def make_instrument(symbol: str = "sh600519", name: str = "贵州茅台") -> Instrument:
    return Instrument(symbol, Market.CN, InstrumentKind.STOCK, name)


def make_candidate(
    *,
    synthetic: bool = False,
    dimension: DimensionResult | None = None,
    score: float = 72.5,
    rank: int | None = 1,
) -> Candidate:
    technical = dimension if dimension is not None else make_dimension()
    meta = {"data_synthetic": True} if synthetic else {}
    return Candidate(
        instrument=make_instrument(),
        dimensions={"technical": technical},
        score=score,
        rank=rank,
        meta=meta,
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
        factor_versions={"resonance": "1.0.0"},
        rule_versions={"min_bars": "1.0.0"},
        capabilities_used=("bars",),
        data_sources=("synthetic",),
        code_fingerprint="0123456789abcdef0123456789abcdef",
        data_fingerprint="fedcba9876543210fedcba9876543210",
        degraded=("样本不足：势层窗口不足",),
        notes=("离线测试清单",),
    )


def make_context(
    section_id: str,
    *,
    candidate: Candidate | None = None,
    dimension: DimensionResult | None = None,
    readings: dict | None = None,
    manifest: RunManifest | None = None,
) -> SectionContext:
    candidates = make_candidate()
    return SectionContext(
        section_id=section_id,
        candidate=candidate if candidate is not None else candidates,
        dimension=dimension if dimension is not None else candidates.dimensions["technical"],
        readings=make_readings() if readings is None else readings,
        manifest=manifest if manifest is not None else make_manifest(),
        spec={"spec_id": "technical-default", "spec_version": 1, "params": {}},
        options={"mode": "candidate", "generated_at": "2026-11-13T12:00:00"},
    )


@pytest.fixture(autouse=True)
def _ensure_registered():
    """保证内置段落已注册（render_report 也会自保注册）。"""
    register_builtin_sections()
    yield


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------
class TestRegistration:
    def test_all_builtin_sections_registered(self):
        for section_id in SECTIONS:
            assert section_id in REPORT_SECTIONS
            assert isinstance(resolve_renderer(section_id), SectionRenderer)

    def test_generic_fallback_registered(self):
        assert GENERIC_SECTION_ID in REPORT_SECTIONS
        fallback = resolve_renderer(GENERIC_SECTION_ID)
        assert isinstance(fallback, GenericSectionRenderer)
        assert fallback.section_id == GENERIC_SECTION_ID

    def test_register_builtin_sections_is_idempotent(self):
        count_before = len(REPORT_SECTIONS)
        added = register_builtin_sections()
        assert added == []
        assert len(REPORT_SECTIONS) == count_before

    def test_register_section_twice_returns_false(self):
        renderer = GenericSectionRenderer()
        assert register_section(renderer) is False

    def test_builtin_renderer_orders_are_monotonic(self):
        orders = [renderer.order for renderer in BUILTIN_SECTION_RENDERERS]
        assert orders == sorted(orders)

    def test_section_renderer_abstract(self):
        with pytest.raises(TypeError):
            SectionRenderer()  # type: ignore[abstract]

    def test_unknown_section_resolves_to_generic(self):
        renderer = resolve_renderer("future.unknown")
        assert isinstance(renderer, GenericSectionRenderer)

    def test_section_context_defaults(self):
        ctx = SectionContext(section_id="global.header")
        assert ctx.readings == {}
        assert ctx.options == {}
        assert ctx.candidate is None and ctx.dimension is None and ctx.manifest is None


# ---------------------------------------------------------------------------
# 内置段落内容
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("section_id", SECTIONS)
def test_every_builtin_section_renders_section_block(section_id):
    html = render_section(make_context(section_id))
    assert html.startswith("<section")
    assert html.rstrip().endswith("</section>")
    assert f'data-section="{section_id}"' in html


@pytest.mark.parametrize(
    ("section_id", "expected"),
    [
        ("global.header", ["贵州茅台", "sh600519", "数据截止", "2026-11-12", "技术面分析报告"]),
        ("global.verdict", ["结论摘要", "综合分", "72.50", "四项同向", "与势同向", "力度要点"]),
        ("technical.summary", ["技术面总览", "分型", "笔", "段", "势", "SUM_DEV", "力度状态"]),
        ("technical.ma", ["均线读数", "110.00", "100.00", "乖离%", "排列"]),
        ("technical.levels", ["四级方向与离差", "DEV", "MEAN_DEV", "+1", "valid"]),
        ("technical.strength", ["力度比较", "power", "同向比", "1.20", "口径", "状态"]),
        ("technical.segments", ["最近 8 类区间", "2026-06-01", "F&gt;M&gt;S·向上", "涨跌%"]),
        ("technical.evidence", ["证据与降级", "四层方向四项同向"]),
        ("global.manifest", ["运行清单", "run-20261113T120000-abcdef", "契约版本", "数据源", "代码指纹"]),
        ("global.disclaimer", ["口径与免责", "定义/分型笔段势-均线组-方向-力度.md", "不构成任何投资建议"]),
    ],
)
def test_builtin_section_contains_expected_content(section_id, expected):
    html = render_section(make_context(section_id))
    for needle in expected:
        assert needle in html, f"{section_id} 缺少 {needle!r}"


def test_header_shows_synthetic_banner():
    candidate = make_candidate(synthetic=True)
    html = render_section(make_context("global.header", candidate=candidate))
    assert "合成数据" in html
    assert "不代表真实行情" in html


def test_header_shows_degraded_box():
    dimension = make_dimension(
        status=DimensionStatus.DEGRADED,
        degraded=["样本不足：势层仅 600 根，需要 1024 根。"],
    )
    candidate = make_candidate(dimension=dimension)
    html = render_section(make_context("global.header", candidate=candidate, dimension=dimension))
    assert "数据降级提示" in html
    assert "样本不足：势层仅 600 根" in html
    assert "降级" in html


def test_evidence_section_renders_degraded_items():
    dimension = make_dimension(
        status=DimensionStatus.DEGRADED,
        degraded=["字段缺失：势的 S 无效。"],
    )
    html = render_section(
        make_context("technical.evidence", candidate=make_candidate(dimension=dimension), dimension=dimension)
    )
    assert "降级项" in html
    assert "字段缺失：势的 S 无效。" in html


def test_manifest_section_shows_run_info():
    html = render_section(make_context("global.manifest", manifest=make_manifest()))
    assert "0123456789abcdef" in html  # 指纹（截断展示）
    assert "离线测试清单" in html
    assert "样本不足：势层窗口不足" in html


def test_strength_section_uses_thresholds_from_spec():
    ctx = make_context("technical.strength")
    ctx.spec = {
        "spec_id": "strength-default",
        "spec_version": 1,
        "params": {
            "weak_ratio": 0.8,
            "strong_ratio": 1.2,
            "very_weak_ratio": 0.5,
            "very_strong_ratio": 1.5,
        },
    }
    html = render_section(ctx)
    assert "0.80" in html and "1.20" in html and "1.50" in html
    assert "strength-default" in html


# ---------------------------------------------------------------------------
# 缺字段 / 空上下文不崩
# ---------------------------------------------------------------------------
def test_minimal_context_renders_dash_without_crash():
    for section_id in (
        "global.verdict",
        "technical.summary",
        "technical.ma",
        "technical.levels",
        "technical.strength",
        "technical.segments",
    ):
        html = render_section(SectionContext(section_id=section_id))
        assert html.startswith("<section")
        assert "—" in html
        assert "Traceback" not in html


def test_empty_readings_all_sections_no_crash():
    candidate = make_candidate()
    for section_id in SECTIONS:
        html = render_section(
            make_context(
                section_id,
                candidate=candidate,
                dimension=candidate.dimensions["technical"],
                readings={},
            )
        )
        assert html.startswith("<section")
        assert ">nan<" not in html.lower()
        assert ">None<" not in html


def test_missing_level_fields_show_dash_not_nan():
    readings = make_readings()
    readings["levels"]["段"] = {"level": "段"}  # 除 level 外全部缺失
    readings["strength"]["levels"]["段"] = {}
    html = render_section(make_context("technical.summary", readings=readings))
    assert "—" in html
    assert ">nan<" not in html.lower()


def test_nan_values_show_dash():
    readings = make_readings()
    readings["levels"]["笔"].update(
        {"f": float("nan"), "m": None, "s": float("inf"), "dev": float("nan"), "window": None}
    )
    html = render_section(make_context("technical.ma", readings=readings))
    assert ">nan<" not in html.lower()
    assert ">inf<" not in html.lower()
    assert ">None<" not in html
    assert "—" in html


# ---------------------------------------------------------------------------
# 通用兜底（未注册 section_id）
# ---------------------------------------------------------------------------
def test_unregistered_section_uses_generic_fallback():
    dimension = make_dimension()
    ctx = SectionContext(
        section_id="fundamental.summary",
        candidate=make_candidate(),
        dimension=dimension,
        readings=make_readings(),
    )
    html = render_section(ctx)
    assert "无专用渲染器" in html
    assert "向下兼容" in html
    assert "四层方向四项同向" in html  # evidence
    assert "resonance" in html  # factors


def test_generic_fallback_without_dimension_renders_readings():
    html = render_section(
        SectionContext(section_id="future.unknown", readings=make_readings())
    )
    assert "无专用渲染器" in html
    assert "读数" in html
    assert "group_set" in html


def test_generic_fallback_without_any_data():
    html = render_section(SectionContext(section_id="future.empty"))
    assert "无专用渲染器" in html
    assert "没有可用的维度数据" in html


def test_generic_fallback_escapes_injected_evidence():
    dimension = make_dimension(
        evidence=['<script>alert("evidence")</script>'],
        factors={"<img onerror=x>": 1.0},
    )
    html = render_section(
        SectionContext(
            section_id="future.unknown",
            candidate=make_candidate(),
            dimension=dimension,
        )
    )
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<img" not in html


# ---------------------------------------------------------------------------
# 坏渲染器 / 自定义渲染器
# ---------------------------------------------------------------------------
class _BrokenRenderer(SectionRenderer):
    section_id = "test.broken"
    title = "坏段落"

    def render(self, ctx: SectionContext) -> str:  # noqa: ARG002
        raise RuntimeError("<boom> 故意失败")


def test_broken_renderer_degrades_only_that_section():
    renderer = _BrokenRenderer()
    assert register_section(renderer) is True
    try:
        html = render_section(SectionContext(section_id="test.broken"))
        assert html.startswith("<section")
        assert "段落降级" in html
        assert "&lt;boom&gt;" in html
        assert "<boom>" not in html
    finally:
        REPORT_SECTIONS.unregister("test.broken")


def test_custom_registered_section_is_used():
    class _CustomSection(SectionRenderer):
        section_id = "custom.block"
        title = "自定义段落"
        order = 55

        def render(self, ctx: SectionContext) -> str:  # noqa: ARG002
            return '<p class="note">自定义段落内容</p>'

    renderer = _CustomSection()
    assert register_section(renderer) is True
    try:
        html = render_section(SectionContext(section_id="custom.block"))
        assert "自定义段落内容" in html
        assert "无专用渲染器" not in html
    finally:
        REPORT_SECTIONS.unregister("custom.block")


def test_section_title_comes_from_context_or_renderer():
    from_renderer = render_section(make_context("technical.summary"))
    assert "<h2>技术面总览</h2>" in from_renderer
    from_context = render_section(make_context("technical.summary"))
    ctx = make_context("technical.summary")
    ctx.title = "自定义标题"
    assert "<h2>自定义标题</h2>" in render_section(ctx)


def test_section_renderer_escapes_injected_instrument_name():
    candidate = make_candidate()
    candidate.instrument = Instrument(
        "sh600519", Market.CN, InstrumentKind.STOCK, '<script>alert("x")</script>'
    )
    html = render_section(make_context("global.header", candidate=candidate))
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
