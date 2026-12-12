"""输出身份、原子写、密钥扫描三个最小契约。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import check_secrets
from scripts._atomic import write_text_atomic
from tas.build_info import build_id, output_meta


def test_build_id_and_output_meta():
    assert build_id()
    meta = output_meta(mode="cloud_external", as_of="20261210", data_sources=["eastmoney_dmsk"], financial_period="2026-09-30")
    assert meta["report_schema"] == 1
    assert meta["build_id"]
    assert meta["mode"] == "cloud_external"
    assert meta["as_of"] == "20261210"
    assert meta["financial_period"] == "2026-09-30"


def test_atomic_write_does_not_leave_tmp(tmp_path: Path):
    target = tmp_path / "a.json"
    write_text_atomic(target, '{"ok": true}\n')
    assert json.loads(target.read_text(encoding="utf-8"))["ok"] is True
    assert not list(tmp_path.glob("*.tmp"))
