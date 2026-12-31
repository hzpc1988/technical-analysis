"""环境分流：本地 TDX 与云端外部源的最小测试。"""
from __future__ import annotations

from pathlib import Path

from tas.skill.env import detect_environment, screen_argv


def test_env_local_and_cloud(tmp_path: Path, monkeypatch):
    root = tmp_path / "tdx"
    (root / "vipdoc/sh/lday").mkdir(parents=True)
    (root / "vipdoc/sz/lday").mkdir(parents=True)
    monkeypatch.setenv("TAS_TDX_ROOT", str(root))
    assert detect_environment()["mode"] == "local_tdx"
    argv = screen_argv([])
    assert argv[0].endswith("realtime_scan.py")
    assert argv[argv.index("--tdx-root") + 1] == str(root)

    empty = tmp_path / "empty"
    monkeypatch.setenv("TAS_TDX_ROOT", str(empty))
    assert detect_environment()["mode"] == "cloud_external"
    assert screen_argv([])[0].endswith("cloud_select.py")
