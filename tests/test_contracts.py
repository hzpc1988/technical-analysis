"""契约层测试：对象校验 / PIT / JSON 互操作 / 注册表 / 版本。

契约是本技能对外的唯一承诺面，这一层坏了，上层所有测试的通过都没有意义。
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from tas.contracts import (
    BarFrame,
    Candidate,
    Capability,
    ContractError,
    DimensionResult,
    DimensionStatus,
    Direction,
    Instrument,
    InstrumentKind,
    LEVELS,
    LevelReading,
    Market,
    Registry,
    RunManifest,
    Signal,
    StrengthProfile,
    StrengthReading,
    code_fingerprint,
    direction_text,
    dumps,
    new_run_id,
    sha256_json,
    to_jsonable,
)


def _frame(closes: list[float], start: str = "2024-01-02") -> pd.DataFrame:
    close = np.asarray(closes, dtype=float)
    index = pd.bdate_range(start=start, periods=len(close))
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": 1000.0,
        },
        index=index,
    )


class TestInstrument:
    def test_key_and_display(self):
        inst = Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台")
        assert inst.key == "cn:sh600519"
        assert inst.display == "贵州茅台(sh600519)"

    def test_string_enum_coercion(self):
        inst = Instrument("600519", "cn", "stock")  # type: ignore[arg-type]
        assert inst.market is Market.CN
        assert inst.kind is InstrumentKind.STOCK

    def test_empty_symbol_rejected(self):
        with pytest.raises(ContractError):
            Instrument("  ")


class TestBarFrame:
    def test_basic_props(self):
        inst = Instrument("sh600519")
        bar = BarFrame(inst, _frame([10.0, 11.0, 12.0]), source="test", as_of="2024-01-04")
        assert len(bar) == 3
        assert bar.first_date == "2024-01-02"
        assert bar.last_date == "2024-01-04"
        assert bar.close.tolist() == [10.0, 11.0, 12.0]
        assert bar.summary()["bars"] == 3
        assert bar.as_dict()["instrument"]["symbol"] == "sh600519"

    def test_missing_column_rejected(self):
        df = _frame([10.0]).drop(columns=["high"])
        with pytest.raises(ContractError):
            BarFrame(Instrument("x"), df)

    def test_non_finite_close_rejected(self):
        df = _frame([10.0, 11.0])
        df.loc[df.index[1], "close"] = np.nan
        with pytest.raises(ContractError):
            BarFrame(Instrument("x"), df)

    def test_pit_violation_rejected(self):
        df = _frame([10.0, 11.0, 12.0])
        with pytest.raises(ContractError):
            BarFrame(Instrument("x"), df, as_of="2024-01-03")

    def test_sort_and_dedup(self):
        df = _frame([10.0, 11.0, 12.0])
        df = pd.concat([df.iloc[::-1], df.iloc[[1]]])  # 乱序 + 重复
        bar = BarFrame(Instrument("x"), df)
        assert bar.frame.index.is_monotonic_increasing
        assert len(bar) == 3

    def test_tz_aware_index_normalized(self):
        df = _frame([10.0, 11.0])
        df.index = df.index.tz_localize("Asia/Shanghai")
        bar = BarFrame(Instrument("x"), df)
        assert bar.frame.index.tz is None


class TestTmpFixtures:
    """Windows 沙箱回归：tmp_path / tmp_path_factory 必须可读写（见 conftest 覆盖）。"""

    def test_tmp_path_writable(self, tmp_path):
        target = tmp_path / "probe.txt"
        target.write_text("ok", encoding="utf-8")
        assert target.read_text(encoding="utf-8") == "ok"
        assert list(tmp_path.iterdir())

    def test_tmp_path_factory_writable(self, tmp_path_factory):
        path = tmp_path_factory.mktemp("factory_probe")
        (path / "x.txt").write_text("1", encoding="utf-8")
        assert (path / "x.txt").exists()
        assert tmp_path_factory.getbasetemp().exists()


class TestJsonInterop:
    def test_nan_and_inf_become_null(self):
        text = dumps({"a": float("nan"), "b": float("inf"), "c": 1.5})
        data = json.loads(text)
        assert data == {"a": None, "b": None, "c": 1.5}
        assert "NaN" not in text

    def test_enum_dataclass_numpy(self):
        payload = {
            "market": Market.CN,
            "direction": Direction.UP,
            "levels": LEVELS,
            "array": np.array([1, 2, 3]),
            "numpy_float": np.float64(2.5),
        }
        data = json.loads(dumps(payload))
        assert data["market"] == "cn"
        assert data["direction"] == 1
        assert data["levels"] == list(LEVELS)
        assert data["array"] == [1, 2, 3]
        assert data["numpy_float"] == 2.5

    def test_dataframe_and_timestamp(self):
        df = pd.DataFrame({"x": [1, 2]}, index=pd.bdate_range("2024-01-02", periods=2))
        data = json.loads(dumps({"df": df, "ts": pd.Timestamp("2024-01-02")}))
        assert data["df"][0]["x"] == 1
        assert data["ts"].startswith("2024-01-02")

    def test_sha256_json_deterministic(self):
        assert sha256_json({"b": 1, "a": [1, 2]}) == sha256_json({"a": [1, 2], "b": 1})
        assert sha256_json({"a": float("nan")}) == sha256_json({"a": None})


class TestRegistry:
    def test_register_get_duplicate(self):
        reg: Registry = Registry("t")
        obj = object()
        reg.register("x", obj)
        assert reg.get("x") is obj
        assert "x" in reg
        assert reg.keys() == ["x"]
        with pytest.raises(ContractError):
            reg.register("x", object())
        reg.register("x", "other", replace=True)
        assert reg.get("x") == "other"
        reg.unregister("x")
        assert len(reg) == 0

    def test_get_unknown_lists_keys(self):
        reg: Registry = Registry("t")
        reg.register("a", 1)
        with pytest.raises(ContractError) as exc:
            reg.get("missing")
        assert "a" in str(exc.value)

    def test_discover_without_group(self):
        assert Registry("t").discover() == []

    def test_discover_calls_loader(self, monkeypatch):
        """模拟第三方 entry point：值为 register(registry) 可调用对象。"""
        reg: Registry = Registry("t", entry_point_group="tas.test")

        class FakeEntryPoint:
            name = "fake"

            def load(self):
                def register(registry):
                    registry.register("thirdparty", "ok")

                return register

        import tas.contracts.registry as registry_module

        monkeypatch.setattr(registry_module.importlib_metadata, "entry_points", lambda group: [FakeEntryPoint()])
        new_keys = reg.discover()
        assert new_keys == ["thirdparty"]
        assert reg.get("thirdparty") == "ok"
        assert reg.discover() == []  # 幂等

    def test_snapshot_uses_manifest(self):
        reg: Registry = Registry("t")

        class Plugin:
            version = "1.2.3"
            status = "available"

            def manifest(self):
                return {"version": self.version, "status": self.status, "x": 1}

        reg.register("p", Plugin())
        assert reg.snapshot()["p"]["x"] == 1
        assert reg.describe("p")["version"] == "1.2.3"


class TestResults:
    def test_direction_text(self):
        assert direction_text(1) == "向上"
        assert direction_text(-1) == "向下"
        assert direction_text(0) == "无方向"
        assert direction_text(99) == "无方向"

    def test_level_reading_json(self):
        reading = LevelReading(
            level="势", p=64, f=10.0, m=9.0, s=8.0, b=1, c=1, a=1,
            direction=1, perm="F>M>S", state="F>M>S·向上",
            dev=2.0, sum_dev=20.0, mean_dev=1.5, window=10,
            momentum="增强", bars_since_flip=10, flips=3, valid=True,
        )
        data = json.loads(dumps(reading))
        assert data["level"] == "势"
        assert data["direction"] == 1
        assert data["state"] == "F>M>S·向上"
        assert math.isclose(data["mean_dev"], 1.5)

    def test_strength_profile_json(self):
        strong = StrengthReading(
            level="段", direction=1, power=0.02,
            power_prev_same=0.01, ratio_prev_same=2.0,
            power_prev_opposite=0.03, ratio_prev_opposite=0.67,
            momentum="增强", state="极强", flags=("力度增强",), spec_version="1",
        )
        profile = StrengthProfile(
            as_of="2024-01-02", group_set="第1组",
            levels={"分型": strong, "笔": strong, "段": strong, "势": strong},
            resonance="四项同向", resonance_dir=1, alignment_with_shi=4,
            spec_version="1",
        )
        data = json.loads(dumps(profile))
        assert data["levels"]["段"]["ratio_prev_same"] == 2.0
        assert data["alignment_with_shi"] == 4
        assert data["levels"]["段"]["flags"] == ["力度增强"]

    def test_dimension_result_and_candidate_json(self):
        signal = Signal(signal_id="technical.shi.up", dimension="technical", direction=1, strength=60, confidence=0.6, as_of="2024-01-02")
        result = DimensionResult(
            dimension="technical", version="1.0.0", status=DimensionStatus.OK,
            as_of="2024-01-02", score=61.5, factors={"x": float("nan")},
            readings={"a": 1}, signals=[signal], evidence=["e"], degraded=[],
        )
        candidate = Candidate(instrument=Instrument("sh600519"), dimensions={"technical": result}, score=61.5)
        data = json.loads(dumps(candidate))
        assert data["dimensions"]["technical"]["status"] == "ok"
        assert data["dimensions"]["technical"]["factors"]["x"] is None
        assert data["dimensions"]["technical"]["signals"][0]["signal_id"] == "technical.shi.up"

    def test_manifest_json_and_run_id(self):
        manifest = RunManifest(
            run_id=new_run_id(), started_at="2026-11-13T10:00:00",
            as_of="2026-11-13", skill_version="1.0.0", contract_version=1,
            spec_id="technical-baseline", spec_version=1,
            data_sources=("tencent",), capabilities_used=("bars",),
        )
        data = json.loads(dumps(manifest))
        assert data["run_id"].startswith("run-")
        assert data["started_at"] == "2026-11-13T10:00:00"
        assert manifest.run_date == "2026-11-13"
        assert data["data_sources"] == ["tencent"]

    def test_code_fingerprint_stable(self, repo_root):
        first = code_fingerprint(str(repo_root / "tas"))
        second = code_fingerprint(str(repo_root / "tas"))
        assert first == second and len(first) == 64

    def test_capability_values(self):
        assert Capability.BARS.value == "bars"
        assert Capability.FUNDAMENTALS.value == "fundamentals"
        assert Capability.CAPITAL_FLOWS.text == "资金面"

    def test_jsonable_fallback(self):
        class Weird:
            def __str__(self):
                return "weird"

        assert to_jsonable(Weird()) == "weird"
