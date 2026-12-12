# -*- coding: utf-8 -*-
"""巨潮扣非解析回归验收（reports/cninfo_qa）的离线契约测试。

不联网、只读仓库内已落盘的 qa.json / qa.csv / baseline.json，
校验：189 格网格、0.1% 判定口径、汇总自洽、错误分类合法、baseline 无回归。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from scripts import cninfo_qa as qa

ROOT = Path(__file__).resolve().parents[1]
QA_DIR = ROOT / "tests" / "fixtures" / "cninfo_qa"


def _load(name: str):
    return json.loads((QA_DIR / name).read_text(encoding="utf-8"))


class TestQaArtifacts:
    def test_grid_is_189_and_all_cells_present(self):
        payload = _load("qa.json")
        assert payload["checks"]["grid_expected"] == 189
        assert payload["checks"]["grid_actual"] == 189
        assert payload["checks"]["targets_present"] == 189
        assert len(payload["cells"]) == 189
        assert len(payload["symbols"]) == 21
        assert len(payload["periods"]) == 9
        keys = {(cell["symbol"], cell["date"]) for cell in payload["cells"]}
        assert len(keys) == 189

    def test_status_recomputed_from_actual_and_target(self):
        payload = _load("qa.json")
        for cell in payload["cells"]:
            expected = qa.cell_status(cell["actual"], cell["target"])
            assert cell["status"] == expected, (cell["symbol"], cell["date"])
            if cell["status"] == qa.STATUS_OK:
                assert abs(cell["rel_pct"]) <= 0.1
            if cell["status"] == qa.STATUS_ERR:
                assert abs(cell["rel_pct"]) > 0.1

    def test_summary_counts_are_consistent(self):
        payload = _load("qa.json")
        summary = payload["summary"]
        cells = payload["cells"]
        assert summary["cells_total"] == 189
        assert summary["status_counts"]["正确"] == sum(1 for c in cells if c["status"] == "正确")
        assert summary["status_counts"]["错误"] == sum(1 for c in cells if c["status"] == "错误")
        assert summary["status_counts"]["缺失"] == sum(1 for c in cells if c["status"] == "缺失")
        assert summary["cells_with_value"] == 177
        assert summary["parser_attributable_error_count"] + summary["target_vintage_error_count"] \
            == summary["status_counts"]["错误"]

    def test_error_types_are_allowed_and_errors_classified(self):
        payload = _load("qa.json")
        allowed = set(qa.ERROR_TYPES)
        for cell in payload["cells"]:
            if cell["status"] == "错误":
                assert cell["error_type"] in allowed, (cell["symbol"], cell["date"])
                assert cell["error_detail"]
            elif cell["status"] == "缺失":
                assert cell["missing_reason"] in ("无URL", "无表格行")
                assert cell["error_type"] is None
        distribution = payload["error_type_distribution"]
        assert set(distribution) == set(qa.ERROR_TYPES)
        assert sum(distribution.values()) == payload["summary"]["status_counts"]["错误"]
        assert payload["summary"]["error_type_counts"]["缺失"] == payload["summary"]["status_counts"]["缺失"]

    def test_csv_has_189_rows_and_matches_json(self):
        rows = list(csv.reader((QA_DIR / "qa.csv").open(encoding="utf-8-sig")))
        assert len(rows) == 190
        header = rows[0]
        for column in ("代码", "报告期", "东财目标", "解析值", "相对差异%", "状态", "错误类型"):
            assert column in header
        payload = _load("qa.json")
        csv_keys = {(row[0], row[2]) for row in rows[1:]}
        json_keys = {(cell["symbol"], cell["date"]) for cell in payload["cells"]}
        assert csv_keys == json_keys

    def test_anchor_targets_consistent_with_snapshot(self):
        payload = _load("qa.json")
        consistency = payload["checks"]["anchor_target_consistency"]
        assert consistency["checked"] == 60
        assert consistency["mismatch_count"] == 0

    def test_baseline_has_no_regression(self):
        payload = _load("qa.json")
        baseline = _load("baseline.json")
        comparison = qa.compare_baseline(payload["cells"], baseline)
        assert comparison["regression_count"] == 0
        assert comparison["removed_cells"] == []
        assert comparison["unchanged"] + len(comparison["added_cells"]) == 189


class TestClassificationLogic:
    def test_cell_status_tolerance(self):
        assert qa.cell_status(100.0, 100.0) == "正确"
        assert qa.cell_status(100.09, 100.0) == "正确"
        assert qa.cell_status(100.11, 100.0) == "错误"
        assert qa.cell_status(None, 100.0) == "缺失"
        assert qa.cell_status(1.0, None) == "无目标"
        assert qa.cell_status(0.0, 0.0) == "正确"
        assert qa.relative_pct(0.0, 0.0) == 0.0
        assert qa.relative_pct(1.0, 0.0) is None

    def test_unit_factor_detection(self):
        factor = qa.unit_factor(8_715_901.0, 8_710_545_000.0)
        assert factor is not None and factor[0] == 1000
        assert qa.unit_factor(100.0, 100.0) is None

    def test_heuristic_unit_classification(self):
        cell = {"symbol": "sh601600", "code": "601600", "name": "中国铝业",
                "date": "2025-09-30", "actual": 10_716_152.0, "target": 10_713_282_000.0}
        result = qa.classify_error(cell, {"income": {}, "balance": {}, "cashflow": {}}, {}, {})
        assert result["error_type"] == "单位"

    def test_heuristic_total_assets_classification(self):
        cell = {"symbol": "sz000977", "code": "000977", "name": "浪潮信息",
                "date": "2026-09-30", "actual": 176_526_688_391.87, "target": 3_440_718_876.32}
        ref = {"income": {}, "cashflow": {},
               "balance": {"2026-09-30": {"000977": {"TOTAL_ASSETS": 176_526_688_391.87}}}}
        result = qa.classify_error(cell, ref, {}, {})
        assert result["error_type"] == "总资产"

    def test_pdf_evidence_quarterly_table_classification(self):
        cell = {"symbol": "sz000657", "code": "000657", "name": "中钨高新",
                "date": "2024-12-31", "actual": 3_276_403_898.03, "target": 162_411_681.14}
        evidence = {"sz000657|2024-12-31": {
            "found": True, "actual": 3_276_403_898.03, "chosen": {
                "row_label": "营业收入", "section": "分季度主要财务指标", "unit": "",
                "single_col": False, "standalone": True, "prefix_tail": "营业收入",
                "last_number_before": None}}}
        result = qa.classify_error(cell, {"income": {}, "balance": {}, "cashflow": {}}, evidence, {})
        assert result["error_type"] == "表选错"

    def test_pdf_evidence_restatement_classification(self):
        cell = {"symbol": "sh600362", "code": "600362", "name": "江西铜业",
                "date": "2024-12-31", "actual": 8_287_226_783.0, "target": 8_219_280_823.0}
        evidence = {"sh600362|2024-12-31": {
            "found": True, "actual": 8_287_226_783.0, "chosen": {
                "row_label": "归属于上市公司股东的扣除非经常性损益的净利润",
                "section": "主要会计数据", "unit": "", "single_col": False,
                "standalone": True, "prefix_tail": "净利润", "last_number_before": 6_962_197_980.0}}}
        result = qa.classify_error(cell, {"income": {}, "balance": {}, "cashflow": {}}, evidence, {})
        assert result["error_type"] == "其他"
        assert "重述" in result["cause"]

    def test_baseline_comparison_signals_regression_and_fix(self):
        cells = [
            {"symbol": "a", "date": "d1", "status": "错误"},
            {"symbol": "b", "date": "d1", "status": "正确"},
            {"symbol": "c", "date": "d1", "status": "正确"},
        ]
        baseline = {"generated_at": "t", "cells": {
            "a|d1": {"status": "正确"}, "b|d1": {"status": "错误"}, "c|d1": {"status": "缺失"}}}
        comparison = qa.compare_baseline(cells, baseline)
        assert comparison["regression_count"] == 1  # a: 正确→错误
        assert comparison["fix_count"] == 2          # b: 错误→正确；c: 缺失→正确
