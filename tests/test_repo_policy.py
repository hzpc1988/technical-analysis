"""仓库定位与 BARSLAST 语义守卫。

这两个测试不是解释性文档，而是防止以后又把“通达信兼容”当成默认目标，
或者把无事件的 BARSLAST 静默改成 0。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from tas.engine import divergence as dv
from tas.engine.audit import ref


ROOT = Path(__file__).resolve().parents[1]


def test_repo_positioning_is_explicit():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for phrase in (
        "最初借鉴",
        "不是日常参考",
        "不是兼容目标",
        "生产默认",
        "不得伪造 0",
        "基线适配器",
    ):
        assert phrase in text, f"AGENTS.md 缺少定位约束：{phrase}"


def test_barslast_safe_default_and_legacy_adapter_are_distinct():
    # 生产安全语义：无事件 = 无有效值
    assert np.isnan(dv.tdx_barslast([False, False])).all()
    # 通达信基线适配器：无事件 = 0，仅供对拍，不是生产默认
    assert ref.barslast([False, False]) == [0, 0]
