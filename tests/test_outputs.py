"""输出层测试：四个固定文件、CSV 表头与 utf-8-sig、JSON 可解析、摘要与覆盖写。"""
from __future__ import annotations

import csv
import json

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
from tas.screening.outputs import (
    REJECTED_FILE,
    REJECTED_HEADERS,
    RESULTS_FILE,
    SELECTED_FILE,
    SELECTED_HEADERS,
    SUMMARY_FILE,
    write_outputs,
)


# ---------------------------------------------------------------------------
# 伪造数据
# ---------------------------------------------------------------------------
def make_readings(direction: int = 1, state: str = "强", flags=("力度增强",)) -> dict:
    levels = {
        level: {
            "level": level,
            "direction": direction,
            "perm": "F>M>S",
            "state": "F>M>S·向上",
            "valid": True,
        }
        for level in ("分型", "笔", "段", "势")
    }
    strength_levels = {
        level: {
            "level": level,
            "direction": direction,
            "power": 0.03,
            "ratio_prev_same": 1.2,
            "momentum": "增强",
            "state": state,
            "flags": list(flags),
        }
        for level in ("分型", "笔", "段", "势")
    }
    return {
        "levels": levels,
        "strength": {
            "levels": strength_levels,
            "resonance": "四项同向",
            "resonance_dir": direction,
            "alignment_with_shi": 4,
        },
        "alignment": {"with_shi": 4, "all_up": True, "all_down": False},
    }


def make_candidate(
    symbol: str,
    name: str,
    *,
    score: float = 80.0,
    rank: int = 1,
    readings: dict | None = None,
    last_date: str = "2026-11-12",
    synthetic: bool = False,
) -> Candidate:
    dimensions = {}
    if readings is not None:
        dimensions["technical"] = DimensionResult(
            dimension="technical",
            version="1.0.0",
            status=DimensionStatus.OK,
            score=score,
            readings=readings,
        )
    return Candidate(
        instrument=Instrument(symbol, Market.CN, InstrumentKind.STOCK, name),
        dimensions=dimensions,
        score=score,
        rank=rank,
        meta={
            "bars": 1500,
            "first_date": "2020-01-02",
            "last_date": last_date,
            "close": 12.34,
            "source": "fake",
            "adjust": "qfq",
            "as_of": "2026-11-13",
            "data_synthetic": synthetic,
            "dimension_status": {"technical": "ok"},
            "filter_reasons": {},
        },
    )


def make_manifest() -> RunManifest:
    return RunManifest(
        run_id="screen-20261113T113000-abcdef",
        started_at="2026-11-13T11:30:00",
        finished_at="2026-11-13T11:30:01",
        as_of="2026-11-13",
        skill_version="1.0.0",
        contract_version=1,
        spec_id="technical-baseline",
        spec_version=1,
        dimension_versions={"technical": "1.0.0"},
        factor_versions={},
        rule_versions={"bars.min_bars": "1.0.0"},
        capabilities_used=("bars",),
        data_sources=("fake",),
        code_fingerprint="a" * 64,
        data_fingerprint="b" * 64,
        degraded=("planned 维度 fundamental 已启用但尚未实现",),
        notes=("基线示例",),
    )


def make_result(*, selected=None, rejected=None, degraded=None, analyzed=3) -> ScreenResult:
    default_rejected = [
        {"symbol": "sz000858", "name": "五粮液", "rule_id": "price.min", "reason": "收盘价 1.50 低于下限 2.00"},
        {"symbol": "sh601318", "name": "中国平安", "rule_id": "select.top_n", "reason": "排名第 3，未进入 Top 2"},
    ]
    return ScreenResult(
        spec_id="technical-baseline",
        spec_version=1,
        as_of="2026-11-13",
        universe_size=5,
        analyzed=analyzed,
        selected=list(selected or []),
        rejected=list(default_rejected if rejected is None else rejected),
        degraded=list(
            ["data.error: cn:sz000001 模拟取数失败", "planned 维度 fundamental 未实现"]
            if degraded is None
            else degraded
        ),
        manifest=make_manifest(),
    )


def _read_csv(path):
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------
class TestWriteOutputs:
    def test_four_files_created(self, tmp_path):
        result = make_result(selected=[make_candidate("sh600519", "贵州茅台")])
        paths = write_outputs(result, tmp_path / "out")
        assert set(paths) == {"selected", "rejected", "results", "summary"}
        out = tmp_path / "out"
        assert (out / SELECTED_FILE).is_file()
        assert (out / REJECTED_FILE).is_file()
        assert (out / RESULTS_FILE).is_file()
        assert (out / SUMMARY_FILE).is_file()
        for key, path in paths.items():
            assert path.is_file(), key
            assert path.name in {SELECTED_FILE, REJECTED_FILE, RESULTS_FILE, SUMMARY_FILE}

    def test_parent_directory_created(self, tmp_path):
        result = make_result(selected=[make_candidate("sh600519", "贵州茅台")])
        paths = write_outputs(result, tmp_path / "deep" / "nested" / "dir")
        assert all(path.parent == tmp_path / "deep" / "nested" / "dir" for path in paths.values())

    def test_selected_csv_utf8_sig_and_headers(self, tmp_path):
        candidate = make_candidate(
            "sh600519",
            "贵州茅台",
            score=87.6543,
            rank=1,
            readings=make_readings(direction=1, state="强", flags=("力度增强", "同向力度衰减")),
        )
        paths = write_outputs(make_result(selected=[candidate]), tmp_path)
        raw = paths["selected"].read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        rows = _read_csv(paths["selected"])
        assert tuple(rows[0]) == SELECTED_HEADERS
        assert len(rows) == 2
        row = dict(zip(rows[0], rows[1]))
        assert row["symbol"] == "sh600519"
        assert row["name"] == "贵州茅台"
        assert row["market"] == "cn"
        assert row["score"] == "87.6543"
        assert row["rank"] == "1"
        assert row["势方向"] == "向上"
        assert row["段方向"] == "向上"
        assert row["分型方向"] == "向上"
        assert row["势力度"] == "强"
        assert row["resonance"] == "四项同向"
        assert row["flags"] == "力度增强；同向力度衰减"
        assert row["last_date"] == "2026-11-12"

    def test_selected_csv_missing_readings_uses_dash(self, tmp_path):
        candidate = make_candidate("sh600519", "贵州茅台", readings=None)
        paths = write_outputs(make_result(selected=[candidate]), tmp_path)
        rows = _read_csv(paths["selected"])
        row = dict(zip(rows[0], rows[1]))
        assert row["势方向"] == "—"
        assert row["势力度"] == "—"
        assert row["resonance"] == "—"
        assert row["flags"] == "—"

    def test_selected_csv_empty(self, tmp_path):
        paths = write_outputs(make_result(selected=[]), tmp_path)
        rows = _read_csv(paths["selected"])
        assert tuple(rows[0]) == SELECTED_HEADERS
        assert len(rows) == 1

    def test_rejected_csv(self, tmp_path):
        paths = write_outputs(make_result(), tmp_path)
        raw = paths["rejected"].read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        rows = _read_csv(paths["rejected"])
        assert tuple(rows[0]) == REJECTED_HEADERS
        assert len(rows) == 3
        assert rows[1][0] == "sz000858"
        assert rows[1][2] == "price.min"
        assert rows[1][3] == "收盘价 1.50 低于下限 2.00"

    def test_results_json_parseable(self, tmp_path):
        selected = [
            make_candidate("sh600519", "贵州茅台", score=90.0, rank=1, readings=make_readings()),
            make_candidate("sz000001", "平安银行", score=70.0, rank=2, readings=make_readings(direction=-1, state="弱")),
        ]
        paths = write_outputs(make_result(selected=selected), tmp_path)
        data = json.loads(paths["results"].read_text(encoding="utf-8"))
        assert data["spec_id"] == "technical-baseline"
        assert data["spec_version"] == 1
        assert data["universe_size"] == 5
        assert data["analyzed"] == 3
        assert len(data["selected"]) == 2
        assert data["selected"][0]["instrument"]["symbol"] == "sh600519"
        assert data["selected"][0]["rank"] == 1
        assert data["degraded"]
        assert data["manifest"]["run_id"] == "screen-20261113T113000-abcdef"
        assert data["manifest"]["code_fingerprint"] == "a" * 64
        # JSON 不允许 NaN 字面量；results 必须可被严格解析
        assert "NaN" not in paths["results"].read_text(encoding="utf-8")

    def test_summary_markdown(self, tmp_path):
        selected = [make_candidate("sh600519", "贵州茅台", score=90.0, rank=1, readings=make_readings())]
        rejected = [{"symbol": "sz000858", "name": "五粮液", "rule_id": "select.top_n", "reason": "排名第 2，未进入 Top 1"}]
        paths = write_outputs(make_result(selected=selected, rejected=rejected), tmp_path)
        text = paths["summary"].read_text(encoding="utf-8")
        assert "technical-baseline" in text
        assert "技术面选股结果" in text
        assert "完成分析：3 只" in text
        assert "入选：1 只" in text
        assert "| 1 | sh600519 | 贵州茅台 | 90.00 |" in text
        assert "## 拒绝原因分布" in text
        assert "select.top_n" in text
        assert "## 降级项" in text
        assert "data.error: cn:sz000001" in text
        assert "不构成买卖建议" in text
        assert "screen-20261113T113000-abcdef" in text
        assert "fake" in text

    def test_summary_empty_selection(self, tmp_path):
        paths = write_outputs(make_result(selected=[], rejected=[]), tmp_path)
        text = paths["summary"].read_text(encoding="utf-8")
        assert "本次没有标的入选" in text
        assert "（无）" in text

    def test_summary_synthetic_banner(self, tmp_path):
        candidate = make_candidate("sh600519", "贵州茅台", readings=make_readings(), synthetic=True)
        paths = write_outputs(make_result(selected=[candidate]), tmp_path)
        text = paths["summary"].read_text(encoding="utf-8")
        assert "合成数据" in text

    def test_overwrite_is_stable(self, tmp_path):
        first = make_result(selected=[make_candidate("sh600519", "贵州茅台", score=80.0, rank=1)])
        paths = write_outputs(first, tmp_path)
        text_first = paths["results"].read_text(encoding="utf-8")
        second = make_result(selected=[make_candidate("sh600519", "贵州茅台", score=95.0, rank=1)])
        paths_second = write_outputs(second, tmp_path)
        text_second = paths_second["results"].read_text(encoding="utf-8")
        assert text_first != text_second
        assert json.loads(text_second)["selected"][0]["score"] == 95.0
        # 文件名固定，重复写不产生新文件
        names = {path.name for path in (tmp_path).iterdir()}
        assert names == {SELECTED_FILE, REJECTED_FILE, RESULTS_FILE, SUMMARY_FILE}

    def test_deterministic_bytes(self, tmp_path):
        result = make_result(selected=[make_candidate("sh600519", "贵州茅台", readings=make_readings())])
        first = write_outputs(result, tmp_path / "a")
        second = write_outputs(result, tmp_path / "b")
        for key in ("selected", "rejected", "results", "summary"):
            assert first[key].read_bytes() == second[key].read_bytes(), key

    def test_no_emoji_in_summary(self, tmp_path):
        paths = write_outputs(make_result(selected=[make_candidate("sh600519", "贵州茅台", readings=make_readings())]), tmp_path)
        text = paths["summary"].read_text(encoding="utf-8")
        for char in text:
            assert not (0x1F000 <= ord(char) <= 0x1FAFF), f"摘要不应含 emoji：{char!r}"
