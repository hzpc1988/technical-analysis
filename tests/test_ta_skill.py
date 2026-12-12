"""指针化 .ta-skill.json 的守卫：不得再复制触发词或引用死链。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_ta_skill_is_pointer_and_paths_exist():
    data = json.loads((ROOT / ".ta-skill.json").read_text(encoding="utf-8"))
    assert "不做评分/选股" not in data["one_liner"]
    assert data["triggers_source"] == "tas/skill/triggers.py"
    for rel in ("SKILL.md", "AGENTS.md", "定义/三个技术条件口径.md", "scripts/cloud_select.py"):
        assert (ROOT / rel).exists(), rel
    assert data["version_source"] == "VERSION"
    assert "triggers" not in data  # 禁止第二份触发词清单
