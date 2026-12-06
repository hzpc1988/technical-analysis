"""触发词路由测试：裸标的/动作词/帮助/未知；并与 SKILL.md 不漂移。"""
from __future__ import annotations

import re
from pathlib import Path

from tas.skill import triggers as trig


class TestRoute:
    def test_analyze_triggers_need_symbol(self):
        for token in trig.ANALYZE_TRIGGERS:
            intent, rest = trig.route([token, "600519"])
            assert intent == "analyze", token
            assert rest == ["600519"]
            assert trig.route([token])[0] == "help"

    def test_help_triggers(self):
        for token in ("帮助", "help", "用法", "-h", "--help"):
            assert trig.route([token])[0] == "help"

    def test_unknown_not_guessed(self):
        assert trig.route(["这不是一个标的啊"])[0] == "unknown"
        assert trig.route([])[0] == "help"

    def test_bare_symbol_routes_to_analyze(self):
        assert trig.route(["600519"])[0] == "analyze"
        assert trig.route(["sh000300"])[0] == "analyze"

    def test_punctuation_stripped(self):
        assert trig.route(["600519，"])[0] == "analyze"

    def test_selection_triggers_route_screen(self):
        for token in trig.SCREEN_TRIGGERS:
            assert trig.route([token])[0] == "screen"
        assert trig.route(["扫描", "600519"])[0] == "unknown"


class TestSkillDocSync:
    @staticmethod
    def _section(repo_root: Path) -> str:
        text = (repo_root / "SKILL.md").read_text(encoding="utf-8")
        match = re.search(r"## 触发词.*?(?=\n## )", text, re.DOTALL)
        assert match, "SKILL.md 缺少『## 触发词』段落"
        return match.group(0)

    def test_all_registered_triggers_in_skill_md(self, repo_root):
        section = self._section(repo_root)
        for token in trig.ANALYZE_TRIGGERS + trig.SCREEN_TRIGGERS + trig.HELP_TRIGGERS:
            assert token in section, f"triggers.py 有 {token!r}，但 SKILL.md 没有"

    def test_describe_mentions_analyze(self):
        assert "分析" in trig.describe_triggers()
