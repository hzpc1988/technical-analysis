"""单标的 HTML 报告测试：段落齐全、单文件无外链、确定性、无评分/选股残留。"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from tas.contracts import (
    Candidate,
    DimensionResult,
    DimensionStatus,
    Instrument,
    InstrumentKind,
    LEVELS,
    Market,
    RunManifest,
)
from tas.report.html import render_report


def _level(level: str, direction: int = 1) -> dict:
    return {
        "level": level,
        "p": 1,
        "f": 10.0,
        "m": 9.5,
        "s": 9.0,
        "b": 1,
        "c": 1,
        "a": 1,
        "direction": direction,
        "perm": "F>M>S",
        "state": "F>M>S·向上",
        "dev": 1.0,
        "sum_dev": 2.0,
        "mean_dev": 0.5,
        "window": 4,
        "momentum": "增强",
        "bars_since_flip": 4,
        "flips": 3,
        "valid": True,
    }


def _readings() -> dict:
    payload = {
        "group_set": "第1组",
        "N": 1.0,
        "levels": {level: _level(level) for level in LEVELS},
        "strength": {
            "as_of": "2026-11-25",
            "group_set": "第1组",
            "levels": {
                level: {
                    "level": level,
                    "direction": 1,
                    "power": 1.2,
                    "power_prev_same": 1.0,
                    "ratio_prev_same": 1.2,
                    "power_prev_opposite": 1.0,
                    "ratio_prev_opposite": 1.1,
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
            "spec_version": "strength-default@1",
            "notes": [],
        },
        "segments": {level: [] for level in LEVELS},
        "bars": {"count": 1000, "first_date": "2020-01-02", "last_date": "2026-11-25", "source": "synthetic", "adjust": "qfq", "as_of": "2026-11-25"},
        "alignment": {"with_shi": 4, "all_up": True, "all_down": False},
        "divergences": {
            "direction": "both",
            "levels": {
                "DBL_1N": {"direction": "bottom", "child_group": "1N", "parent_group": "4N", "active": True, "status": "ok", "child_sum_dev": -2.0, "prior_extreme": -5.0, "bars_since_parent_extreme": 10, "reference_dev_active": False},
                "TOP_4N": {"direction": "top", "child_group": "4N", "parent_group": "16N", "active": False, "status": "no_divergence"},
            },
            "active": ["DBL_1N"],
            "degraded": [],
            "config": {"numerical": "compensated", "compare": "sum", "fingerprint": "abc"},
        },
        "divergence_summary": {"active_count": 1, "bottom_count": 1, "top_count": 0, "direction_state": "bottom_only"},
        "ma_alignment": {
            "directions": ["bull"],
            "levels": {
                "JX_32N": {"base": 32, "direction": "bull", "active": True, "status": "ok", "ma1": 110.0, "ma2": 105.0, "ma4": 100.0, "slow_ref": 99.0, "continuous_fast": True, "continuous_mid": True, "slow_ok": True},
                "JX_256N": {"base": 256, "direction": "bull", "active": False, "status": "insufficient"},
            },
            "active": ["JX_32N"],
            "config": {"bases": [32, 64, 128, 256], "directions": ["bull"], "rel_eps": 1e-12, "fingerprint": "m1"},
        },
    }

    levels = payload["levels"]
    strength = payload["strength"]
    label = {"第1组": "第1组（默认/标准组）", "第2组": "第2组（2倍组）", "第3组": "第3组（4倍组）"}
    payload["group_label"] = label["第1组"]
    payload["groups"] = {
        group: {"group_set": group, "label": label[group], "status": "ok", "invalid_levels": [], "levels": levels, "strength": strength, "alignment": payload["alignment"]}
        for group in label
    }
    # 第3组势样本不足的展示
    third = payload["groups"]["第3组"]
    third["status"] = "insufficient"
    third["invalid_levels"] = ["势"]
    third["levels"] = {level: dict(item) for level, item in levels.items()}
    third["levels"]["势"].update({"direction": 0, "valid": False, "state": "—·缺线", "perm": "—"})
    return payload


def make_candidate(*, synthetic: bool = False, degraded: list | None = None) -> Candidate:
    dimension = DimensionResult(
        dimension="technical",
        version="2.1.0",
        status=DimensionStatus.DEGRADED if degraded else DimensionStatus.OK,
        as_of="2026-11-25",
        readings=_readings(),
        evidence=["四层方向：势向上 · 段向上 · 笔向上 · 分型向上", "背离：底背离 DBL_1N；顶背离 无", "均线多头：JX_32N"],
        degraded=list(degraded or []),
        meta={"report_sections": ["technical.summary", "technical.groups", "technical.ma", "technical.alignment", "technical.levels", "technical.strength", "technical.divergence", "technical.segments", "technical.evidence"]},
    )
    return Candidate(
        instrument=Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台"),
        dimensions={"technical": dimension},
        meta={"data_synthetic": synthetic},
    )


def make_manifest() -> RunManifest:
    return RunManifest(
        run_id="run-test",
        started_at="2026-11-25T10:00:00",
        finished_at="2026-11-25T10:00:01",
        as_of="2026-11-25",
        skill_version="2.1.0",
        contract_version=2,
        spec_id="technical-default",
        spec_version=2,
        dimension_versions={"technical": "2.0.0"},
        data_sources=("synthetic",),
        capabilities_used=("bars",),
        code_fingerprint="abc",
        data_fingerprint="def",
    )


def _render(tmp_path: Path, candidate: Candidate, **kwargs) -> str:
    path = render_report(candidate, tmp_path / "report.html", manifest=make_manifest(), spec=None, generated_at="2026-11-25T10:00:00", **kwargs)
    return path.read_text(encoding="utf-8")


def test_contains_expected_sections(tmp_path):
    html = _render(tmp_path, make_candidate())
    for needle in ("技术面分析报告", "结论摘要", "技术面总览", "三组方向与力度", "第2组（2倍组）", "均线读数", "均线多头条件", "力度比较", "力度比较 · 背离", "最近 8 类区间", "证据与降级", "运行清单", "口径与免责", "不构成任何投资建议"):
        assert needle in html, f"缺少段落：{needle}"


def test_no_score_or_selection_leftovers(tmp_path):
    html = _render(tmp_path, make_candidate())
    for banned in ("综合分", "排名", "技术状态分", "选股", "入选", "CSV 明细"):
        assert banned not in html, f"报告仍含未要求内容：{banned}"


def test_single_file_no_external_resource(tmp_path):
    html = _render(tmp_path, make_candidate(synthetic=True))
    assert "http://" not in html and "https://" not in html
    assert "<script" not in html.lower()
    assert "合成数据" in html


def test_degraded_visible(tmp_path):
    html = _render(tmp_path, make_candidate(degraded=["样本不足：测试降级"]))
    assert "数据降级提示" in html and "测试降级" in html


def test_deterministic(tmp_path):
    first = _render(tmp_path, make_candidate())
    second = _render(tmp_path, make_candidate())
    assert first == second


def test_requires_candidate(tmp_path):
    try:
        render_report([make_candidate()], tmp_path / "report.html", generated_at="2026-11-25T10:00:00")
    except TypeError as exc:
        assert "Candidate" in str(exc)
    else:
        raise AssertionError("列表入参应被拒绝")
