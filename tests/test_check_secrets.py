"""密钥扫描负控：假 token 必须报，测试占位符不得误报。"""
from __future__ import annotations

from pathlib import Path

from scripts.check_secrets import scan


def test_fake_high_entropy_token_is_flagged(tmp_path: Path):
    path = tmp_path / "leak.py"
    token = "abcdefghijklmnopqrstuvwxyz" + "123456"
    path.write_text(f'GITEE_TOKEN = "{token}"\n', encoding="utf-8")
    assert scan([path])


def test_short_test_placeholder_is_allowed(tmp_path: Path):
    path = tmp_path / "test_fixture.py"
    path.write_text('url = "https://tester:token123@gitee.com"\n', encoding="utf-8")
    assert not scan([path])
