"""云端报告必须复用本地的真实技术条件分支文案，不能用“结构”占位。"""
from __future__ import annotations

import scripts.cloud_select as cloud_select


def test_cloud_group_rows_reuse_exact_old_branch_text():
    detail = {"big_dir": -1}
    rows = cloud_select._group_rows({"groups": {"第1组": detail}}, ["第1组"])
    assert rows[0]["tech"] == (
        "64N↑ + JX_64N + 32N↑ + JX_32N + 16N↓ + 4N↓/1N↓/DBL_4N/DBL_1N"
    )
    assert rows[0]["branch"] == "4N↓/1N↓/DBL_4N/DBL_1N"
    assert "结构" not in rows[0]["tech"]


def test_cloud_group_rows_reuse_exact_new_branch_text():
    detail = {"case": "情形1", "big_dir": -1}
    rows = cloud_select._group_rows({"new_groups": {"新第1组": detail}}, ["新第1组"])
    assert rows[0]["tech"] == "64N↑ + JX_64N + 32N↑ + JX_32N + 16N↑ + 4N↓①/DBL_1N"
    assert rows[0]["branch"] == "4N↓①/DBL_1N"
