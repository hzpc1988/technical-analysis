"""选股管线测试：伪造 hub + 伪造维度 + 局部 Registry，全链路离线、确定性。

覆盖：取数→分析→过滤→评分→选择、单标的失败隔离、planned 维度跳过、
data.error 降级可见、确定性（同 now 两次运行结果字节一致）、manifest 完整。
"""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tas.contracts import (
    BarFrame,
    Candidate,
    DataError,
    DimensionResult,
    DimensionStatus,
    Instrument,
    InstrumentKind,
    Market,
    RunManifest,
    SpecError,
    dumps,
)
from tas.contracts.registry import Registry
from tas.dimensions.base import AnalysisDimension, PlannedDimension, make_result
from tas.factors.base import Factor
from tas.screening.pipeline import analyze_instruments, run_screening
from tas.screening.rules import register_builtin_rules
from tas.screening.spec import (
    DimensionSpec,
    FilterSpec,
    ScoringSpec,
    SelectSpec,
    load_selection_spec,
)

NOW = "2026-11-13T11:30:00"
AS_OF = "2026-11-13"
LAST_DATE = "2026-11-12"
BARS = 400


# ---------------------------------------------------------------------------
# 伪造数据源
# ---------------------------------------------------------------------------
class FakeHub:
    """离线 hub：确定性 OHLC、可指定失败标的与低价标的。"""

    provider_id = "fake"

    def __init__(self, *, fail_symbols=(), low_price_symbols=(), bars: int = BARS):
        self.fail_symbols = set(fail_symbols)
        self.low_price_symbols = set(low_price_symbols)
        self.bars = bars
        self.calls = []
        self.fetch_many_calls = 0

    def available(self, capability) -> bool:  # noqa: ARG002
        return True

    def describe(self):
        return {"bars": [{"provider_id": self.provider_id, "priority": 1, "available": True}]}

    def _frame(self, instrument: Instrument, adjust: str, as_of: str) -> BarFrame:
        n = self.bars
        index = pd.bdate_range(end=LAST_DATE, periods=n)
        if instrument.symbol in self.low_price_symbols:
            close = np.full(n, 1.5, dtype=float)
        else:
            close = 10.0 + np.arange(n, dtype=float) * 0.01
        open_ = close * 0.999
        high = close * 1.01
        low = close * 0.99
        frame = pd.DataFrame(
            {"open": open_, "high": high, "low": low, "close": close}, index=index
        )
        return BarFrame(
            instrument=instrument,
            frame=frame,
            source="fake",
            adjust=adjust,
            as_of=as_of,
            meta={"synthetic": True},
        )

    def get_bars(self, instrument: Instrument, start: str = "2018-01-01", end=None, adjust: str = "qfq") -> BarFrame:  # noqa: ARG002
        self.calls.append(instrument.key)
        if instrument.symbol in self.fail_symbols:
            raise DataError(f"模拟取数失败（{instrument.symbol}）")
        return self._frame(instrument, adjust, end or "")

    def get(self, capability, instrument, **kwargs):  # noqa: ARG002
        raise DataError("伪造 hub 不支持 BARS 之外的能力")


class FakeFetchManyHub(FakeHub):
    """实现 fetch_many 的门面式 hub：管线应优先使用它，而不是逐标的 get_bars。"""

    def fetch_many(self, instruments, start="2018-01-01", end=None, as_of=None, workers=4):  # noqa: ARG002
        self.fetch_many_calls += 1
        result = {}
        for instrument in instruments:
            try:
                result[instrument.key] = self._frame(instrument, "qfq", end or "")
            except Exception as exc:  # noqa: BLE001
                result[instrument.key] = exc
        return result


# ---------------------------------------------------------------------------
# 伪造维度 / 因子
# ---------------------------------------------------------------------------
class FakeTechnical(AnalysisDimension):
    dimension_id = "technical"
    display_name = "技术面（测试）"
    version = "9.9.9"
    status = "available"
    required_capabilities = ()
    received_configs: list = []

    def analyze(self, ctx) -> DimensionResult:
        if ctx.instrument.symbol == "sh601318":
            raise RuntimeError("模拟维度异常")
        FakeTechnical.received_configs.append(dict(ctx.config or {}))
        score = 60.0 + float(sum(ord(char) for char in ctx.instrument.symbol) % 10)
        return make_result(
            self.dimension_id,
            self.version,
            as_of=ctx.as_of,
            score=score,
            factors={"resonance": 3.0},
            readings={
                "levels": {"势": {"level": "势", "direction": 1, "perm": "F>M>S"}},
                "strength": {"levels": {"势": {"state": "强", "flags": [], "momentum": "持平"}}},
                "alignment": {"with_shi": 3, "all_up": True, "all_down": False},
            },
        )


class FakeFundamentalAvailable(AnalysisDimension):
    dimension_id = "fundamental"
    display_name = "基本面（测试）"
    version = "2.0.0"
    status = "available"
    required_capabilities = ()

    def analyze(self, ctx) -> DimensionResult:
        score = 50.0 + float(len(ctx.instrument.symbol) % 5)
        return make_result(self.dimension_id, self.version, as_of=ctx.as_of, score=score)


class FakeFundamentalPlanned(PlannedDimension):
    dimension_id = "fundamental"
    display_name = "基本面（planned）"
    version = "0.1.0"
    roadmap = "测试占位"

    def analyze(self, ctx) -> DimensionResult:  # noqa: ARG002
        raise AssertionError("planned 维度不应被分析")


class FakeUnsupportedDimension(AnalysisDimension):
    dimension_id = "capital"
    display_name = "资金面（测试）"
    version = "0.2.0"
    status = "planned"
    required_capabilities = ()

    def analyze(self, ctx) -> DimensionResult:  # noqa: ARG002
        raise AssertionError("planned 维度不应被分析")


class RawFactor(Factor):
    factor_id = "test.raw"
    dimension = "technical"
    version = "3.3.3"
    direction = 1
    description = "测试因子"

    def compute(self, candidate: Candidate):
        return candidate.meta.get("raw")


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
INSTRUMENTS = [
    Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台"),
    Instrument("sz000858", Market.CN, InstrumentKind.STOCK, "五粮液"),
    Instrument("sh601318", Market.CN, InstrumentKind.STOCK, "中国平安"),
    Instrument("sz000001", Market.CN, InstrumentKind.STOCK, "平安银行"),
]


@pytest.fixture()
def dims_registry() -> Registry:
    registry = Registry("dimensions")
    registry.register("technical", FakeTechnical())
    return registry


@pytest.fixture()
def rules_registry() -> Registry:
    registry = Registry("rules")
    register_builtin_rules(registry)
    return registry


@pytest.fixture()
def factors_registry() -> Registry:
    registry = Registry("factors")
    registry.register(RawFactor.factor_id, RawFactor())
    return registry


@pytest.fixture()
def base_spec(repo_root):
    return load_selection_spec(repo_root / "spec" / "selection" / "technical_baseline.json")


def _loader(instruments):
    return lambda path: list(instruments)


def run(spec, hub, *, dims, rules, factors, now=NOW, workers=2, instruments=None):
    return run_screening(
        spec,
        hub,
        dimensions=dims,
        rules=rules,
        factors=factors,
        workers=workers,
        now=now,
        universe_loader=_loader(instruments if instruments is not None else INSTRUMENTS),
    )


# ---------------------------------------------------------------------------
# analyze_instruments
# ---------------------------------------------------------------------------
class TestAnalyzeInstruments:
    def test_fills_meta_and_isolates_data_error(self, dims_registry):
        hub = FakeHub(fail_symbols={"sz000858"})
        candidates = analyze_instruments(
            INSTRUMENTS,
            hub,
            {"technical": {"marker": "ok"}},
            as_of=AS_OF,
            start="2018-01-01",
            adjust="qfq",
            enabled=("technical",),
            dimensions=dims_registry,
            workers=2,
        )
        assert len(candidates) == len(INSTRUMENTS)
        assert [candidate.instrument.symbol for candidate in candidates] == [item.symbol for item in INSTRUMENTS]
        failed = candidates[1]
        assert failed.rejected_by == ["data.error"]
        assert failed.meta["data_error"]
        assert failed.meta["bars"] == 0
        good = candidates[0]
        for key in (
            "bars",
            "first_date",
            "last_date",
            "close",
            "source",
            "adjust",
            "as_of",
            "data_synthetic",
            "dimension_status",
            "filter_reasons",
        ):
            assert key in good.meta, key
        assert good.meta["bars"] == BARS
        assert good.meta["last_date"] == LAST_DATE
        assert good.meta["source"] == "fake"
        assert good.meta["dimension_status"]["technical"] == "ok"
        assert good.dimensions["technical"].version == "9.9.9"
        assert good.dimensions["technical"].score == pytest.approx(
            60.0 + float(sum(ord(c) for c in "sh600519") % 10)
        )
        assert good.score is None  # 评分是管线后续阶段的事，analyze_instruments 不评分

    def test_dimension_exception_isolated(self, dims_registry):
        hub = FakeHub()
        candidates = analyze_instruments(
            INSTRUMENTS,
            hub,
            {},
            as_of=AS_OF,
            enabled=("technical",),
            dimensions=dims_registry,
            workers=1,
        )
        problem = [candidate for candidate in candidates if candidate.instrument.symbol == "sh601318"][0]
        assert problem.dimensions["technical"].status is DimensionStatus.ERROR
        assert problem.meta["dimension_status"]["technical"] == "error"
        assert any("维度分析异常" in item for item in problem.meta["degraded"])
        assert problem.rejected_by == []  # 维度异常不等于标的被拒

    def test_planned_dimension_skipped(self):
        registry = Registry("dimensions")
        registry.register("technical", FakeTechnical())
        registry.register("fundamental", FakeFundamentalPlanned())
        candidates = analyze_instruments(
            INSTRUMENTS[:2],
            FakeHub(),
            {},
            as_of=AS_OF,
            enabled=("technical", "fundamental"),
            dimensions=registry,
            workers=1,
        )
        candidate = candidates[0]
        assert "fundamental" not in candidate.dimensions
        assert candidate.meta["dimension_status"]["fundamental"] == "unsupported"
        assert any("planned" in item for item in candidate.meta["degraded"])

    def test_missing_dimension_registered_skipped(self):
        candidates = analyze_instruments(
            INSTRUMENTS[:1],
            FakeHub(),
            {},
            as_of=AS_OF,
            enabled=("technical", "no_such_dim"),
            dimensions=Registry("dimensions"),
            workers=1,
        )
        candidate = candidates[0]
        assert candidate.meta["dimension_status"]["technical"] == "unsupported"
        assert candidate.meta["dimension_status"]["no_such_dim"] == "unsupported"

    def test_config_passed_to_dimension(self, dims_registry):
        FakeTechnical.received_configs = []
        analyze_instruments(
            INSTRUMENTS[:1],
            FakeHub(),
            {"technical": {"marker": "config", "group_set": "第1组"}},
            as_of=AS_OF,
            enabled=("technical",),
            dimensions=dims_registry,
            workers=1,
        )
        assert FakeTechnical.received_configs[0]["marker"] == "config"

    def test_prefers_fetch_many(self, dims_registry):
        hub = FakeFetchManyHub()
        analyze_instruments(
            INSTRUMENTS[:2],
            hub,
            {},
            as_of=AS_OF,
            enabled=("technical",),
            dimensions=dims_registry,
            workers=2,
        )
        assert hub.fetch_many_calls == 1
        assert hub.calls == []


# ---------------------------------------------------------------------------
# run_screening 主流程
# ---------------------------------------------------------------------------
class TestRunScreening:
    def test_full_chain_and_selection(self, base_spec, dims_registry, rules_registry, factors_registry):
        spec = replace(base_spec, select=SelectSpec(top_n=2, min_score=None))
        result = run(spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry)
        assert result.spec_id == "technical-baseline"
        assert result.spec_version == 1
        assert result.as_of == AS_OF
        assert result.universe_size == 4
        assert result.analyzed == 4
        assert len(result.selected) == 2
        assert [candidate.rank for candidate in result.selected] == [1, 2]
        scores = [candidate.score for candidate in result.selected]
        assert scores == sorted(scores, reverse=True)
        assert len(result.rejected) == 2
        rule_ids = {item["rule_id"] for item in result.rejected}
        assert "select.top_n" in rule_ids
        assert rule_ids == {"select.top_n", "scoring.coverage"}
        assert all(item["reason"] for item in result.rejected)
        selected = result.selected[0]
        for rule_id in ("bars.min_bars", "bars.recency", "price.min"):
            assert rule_id in selected.passed_rules
        assert selected.meta["filter_reasons"] == {}
        assert selected.factors == {}

    def test_manifest_complete(self, base_spec, dims_registry, rules_registry, factors_registry):
        result = run(base_spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry)
        manifest = result.manifest
        assert isinstance(manifest, RunManifest)
        assert manifest.run_id.startswith("screen-")
        assert manifest.started_at == NOW
        assert manifest.as_of == AS_OF
        assert manifest.spec_id == "technical-baseline"
        assert manifest.spec_version == 1
        assert manifest.dimension_versions == {"technical": "9.9.9"}
        assert manifest.capabilities_used == ("bars",)
        assert manifest.data_sources == ("fake",)
        assert re.fullmatch(r"[0-9a-f]{64}", manifest.code_fingerprint)
        assert re.fullmatch(r"[0-9a-f]{64}", manifest.data_fingerprint)
        assert manifest.data_fingerprint == result.manifest.data_fingerprint
        assert manifest.finished_at == NOW
        # results.json 可序列化（NaN/None 都安全）
        assert "technical-baseline" in dumps(result.as_dict())
        # 清单写进结果：完整 as_dict 可 JSON 化
        manifest_dict = result.as_dict()["manifest"]
        assert manifest_dict["data_fingerprint"] == manifest.data_fingerprint

    def test_deterministic_across_runs(self, base_spec, dims_registry, rules_registry, factors_registry):
        spec = replace(base_spec, select=SelectSpec(top_n=3, min_score=None))
        first = run(spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry)
        second = run(spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry)
        assert dumps(first.as_dict()) == dumps(second.as_dict())

    def test_workers_do_not_change_result(self, base_spec, dims_registry, rules_registry, factors_registry):
        first = run(base_spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry, workers=1)
        second = run(base_spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry, workers=4)
        assert dumps(first.as_dict()) == dumps(second.as_dict())

    def test_data_error_isolated_and_visible(self, base_spec, dims_registry, rules_registry, factors_registry):
        hub = FakeHub(fail_symbols={"sz000858"})
        result = run(base_spec, hub, dims=dims_registry, rules=rules_registry, factors=factors_registry)
        assert result.analyzed == 3
        assert result.universe_size == 4
        data_errors = [item for item in result.rejected if item["rule_id"] == "data.error"]
        assert len(data_errors) == 1
        assert data_errors[0]["symbol"] == "sz000858"
        assert "取数失败" in data_errors[0]["reason"]
        assert any(item.startswith(f"data.error: {data_errors[0]['key']} ") for item in result.degraded)
        # 其它标的照常入选（维度异常的那只单独走 scoring.coverage 被拒）
        assert len(result.selected) == 2

    def test_dimension_error_visible_in_degraded(self, base_spec, dims_registry, rules_registry, factors_registry):
        spec = replace(base_spec, select=SelectSpec(top_n=5, min_score=None))
        result = run(spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry)
        assert any("维度分析异常" in item for item in result.degraded)
        # 维度异常的候选仍有其它标的正常评分
        assert result.selected

    def test_planned_dimension_skipped_with_warning(self, base_spec, rules_registry, factors_registry):
        dimensions = dict(base_spec.dimensions)
        dimensions["fundamental"] = DimensionSpec("fundamental", enabled=True, spec_path=None, config={})
        spec = replace(base_spec, dimensions=dimensions)
        registry = Registry("dimensions")
        registry.register("technical", FakeTechnical())
        registry.register("fundamental", FakeFundamentalPlanned())
        result = run(spec, FakeHub(), dims=registry, rules=rules_registry, factors=factors_registry)
        # planned 维度没有参与分析（FakeFundamentalPlanned.analyze 会抛 AssertionError）
        assert any("planned" in item and "fundamental" in item for item in result.degraded)
        for candidate in result.selected:
            assert "fundamental" not in candidate.dimensions
            assert candidate.meta["dimension_status"]["fundamental"] == "unsupported"
        assert result.manifest.dimension_versions == {"technical": "9.9.9"}

    def test_price_filter_rejects_low_price(self, base_spec, dims_registry, rules_registry, factors_registry):
        hub = FakeHub(low_price_symbols={"sz000858"})
        result = run(base_spec, hub, dims=dims_registry, rules=rules_registry, factors=factors_registry)
        rejected = {item["symbol"]: item for item in result.rejected}
        assert "sz000858" in rejected
        assert rejected["sz000858"]["rule_id"] == "price.min"
        assert "低于下限" in rejected["sz000858"]["reason"]

    def test_min_score_filters_selection(self, base_spec, dims_registry, rules_registry, factors_registry):
        spec = replace(base_spec, select=SelectSpec(top_n=5, min_score=99.0))
        result = run(spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry)
        assert result.selected == []
        rule_ids = {item["rule_id"] for item in result.rejected}
        assert "select.min_score" in rule_ids

    def test_unknown_rule_raises_before_fetch(self, base_spec, dims_registry, rules_registry, factors_registry):
        spec = replace(base_spec, filters=(FilterSpec("no.such.rule", {}),))
        with pytest.raises(SpecError) as info:
            run(spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry)
        assert "未注册" in str(info.value)

    def test_unknown_factor_raises(self, base_spec, dims_registry, rules_registry):
        scoring = replace(base_spec.scoring, factor_weights={"no.such.factor": 0.5})
        spec = replace(base_spec, scoring=scoring)
        with pytest.raises(SpecError) as info:
            run(spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=Registry("factors"))
        assert "no.such.factor" in str(info.value)

    def test_factor_weight_applied_and_manifest(self, base_spec, dims_registry, rules_registry, factors_registry):
        scoring = replace(base_spec.scoring, factor_weights={"test.raw": 0.5})
        spec = replace(base_spec, scoring=scoring)
        instruments = INSTRUMENTS[:3]
        hub = FakeHub()
        # 通过 loader 注入的候选没有 raw 值 → 缺失因子按权重重新归一，仍能评分
        result = run(spec, hub, dims=dims_registry, rules=rules_registry, factors=factors_registry, instruments=instruments)
        assert result.manifest.factor_versions == {"test.raw": "3.3.3"}
        assert result.selected

    def test_universe_loader_error(self, base_spec, dims_registry, rules_registry, factors_registry):
        def broken_loader(path):
            raise FileNotFoundError(path)

        with pytest.raises(SpecError) as info:
            run_screening(
                base_spec,
                FakeHub(),
                dimensions=dims_registry,
                rules=rules_registry,
                factors=factors_registry,
                now=NOW,
                universe_loader=broken_loader,
            )
        assert "选股池加载失败" in str(info.value)

    def test_universe_deduplicates(self, base_spec, dims_registry, rules_registry, factors_registry):
        duplicated = [INSTRUMENTS[0], INSTRUMENTS[0], INSTRUMENTS[1]]
        result = run(base_spec, FakeHub(), dims=dims_registry, rules=rules_registry, factors=factors_registry, instruments=duplicated)
        assert result.universe_size == 2
        assert len(result.selected) == 2
