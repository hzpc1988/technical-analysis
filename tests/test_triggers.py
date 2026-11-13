"""触发词路由测试：用户话术 → 意图；并校验 SKILL.md 与 triggers.py 不漂移。

SKILL.md 是给 AI/用户看的入口说明，triggers.py 是执行面；两者必须一致，
否则会出现“文档说能跑、实际认不出”的经典问题。
"""
from __future__ import annotations

import re
from pathlib import Path

from tas.skill import triggers as trig


class TestRoute:
    def test_screen_triggers(self):
        for token in trig.SCREEN_TRIGGERS:
            intent, rest = trig.route([token])
            assert intent == "screen", token
            assert rest == []

    def test_scan_triggers(self):
        for token in trig.SCAN_TRIGGERS:
            intent, rest = trig.route([token, "600519"])
            assert intent == "scan", token
            assert rest == ["600519"]

    def test_analyze_triggers_need_symbol(self):
        for token in trig.ANALYZE_TRIGGERS:
            intent, rest = trig.route([token, "600519"])
            assert intent == "analyze", token
            assert rest == ["600519"]
            # 只有动作词、没有标的 → 帮助，不猜
            assert trig.route([token])[0] == "help"

    def test_help_triggers(self):
        for token in ("帮助", "help", "用法", "-h", "--help"):
            assert trig.route([token])[0] == "help"

    def test_unknown_not_guessed(self):
        assert trig.route(["这不是一个标的啊"])[0] == "unknown"
        assert trig.route([])[0] == "help"

    def test_bare_symbol_routes_to_analyze(self):
        # 依赖 data.normalize 能识别常见代码/名称
        assert trig.route(["600519"])[0] == "analyze"
        assert trig.route(["sh000300"])[0] == "analyze"

    def test_punctuation_stripped(self):
        assert trig.route(["选股。"])[0] == "screen"
        assert trig.route(["600519，"])[0] == "analyze"


class TestSkillDocSync:
    """SKILL.md 的触发词表必须与 triggers.py 的元组一一对应。"""

    @staticmethod
    def _section(repo_root: Path) -> str:
        text = (repo_root / "SKILL.md").read_text(encoding="utf-8")
        match = re.search(r"## 触发词.*?(?=\n## )", text, re.DOTALL)
        assert match, "SKILL.md 缺少『## 触发词』段落"
        return match.group(0)

    def test_all_registered_triggers_in_skill_md(self, repo_root):
        section = self._section(repo_root)
        for token in trig.SCREEN_TRIGGERS + trig.SCAN_TRIGGERS + trig.ANALYZE_TRIGGERS:
            assert token in section, f"triggers.py 有 {token!r}，但 SKILL.md 没有"

    def test_no_unknown_trigger_in_skill_md(self, repo_root):
        section = self._section(repo_root)
        known = set(trig.SCREEN_TRIGGERS + trig.SCAN_TRIGGERS + trig.ANALYZE_TRIGGERS + trig.HELP_TRIGGERS)
        tokens = set(re.findall(r"`([^`]+)`", section))
        # 表格里出现的“纯触发词”必须已在 triggers.py 注册；命令/文件名不在校验范围
        for token in tokens:
            if token.startswith("python") or token.startswith("tas") or " " in token or "." in token:
                continue
            if token in ("600519", "茅台", "沪深300", "AAPL", "^IXIC", "hs300"):
                continue
            assert token in known or token in ("标的",), f"SKILL.md 有未注册触发词 {token!r}"

    def test_describe_triggers_mentions_screen_and_analyze(self):
        text = trig.describe_triggers()
        assert "选股" in text and "分析" in text
