"""文档结构回归：核心文档不得失控膨胀，命令和本地链接必须可落地。"""
from __future__ import annotations

from scripts.check_docs import check


def test_current_docs_quality_gate():
    errors = check()
    assert not errors, "\n".join(errors)
