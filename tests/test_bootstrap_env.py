"""新机/新终端 Python 依赖自动安装：只装可写目录、已就绪零安装、失败清晰退出。"""
from __future__ import annotations

import json
import os
import sys

import pytest

from scripts import bootstrap_env as be

SOURCE_ROOT = be.ROOT


def test_requirements_declared_in_pyproject():
    text = (SOURCE_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for group in ("core", "cloud", "dev"):
        for req in be.REQUIREMENTS[group]:
            assert req.spec in text, f"{req.spec} 未写入 pyproject.toml"


def test_version_comparison():
    assert be._version_ok("2.5.5", (1, 24))
    assert be._version_ok("0.11.10", (0, 11))
    assert be._version_ok("0.2.13", (0, 2, 13))
    assert not be._version_ok("1.23.9", (1, 24))
    assert not be._version_ok("0.10.9", (0, 11))


def test_unreadable_metadata_version_is_missing_not_typeerror(monkeypatch):
    req = be.Requirement("fake", "math", "fake>=1", (1,))
    monkeypatch.setattr(be.importlib.util, "find_spec", lambda _name: object())
    monkeypatch.setattr(be.importlib.metadata, "version", lambda _name: None)
    assert be.missing_requirements(None, (req,)) == ["fake>=1（版本元数据不可读）"]


def test_existing_writable_deps_used_without_install(monkeypatch):
    deps = SOURCE_ROOT.parent / "_deps"
    if not deps.is_dir():
        pytest.skip("current clean clone has no sibling _deps")
    monkeypatch.delenv("TAS_DEPS_DIR", raising=False)
    assert be.missing_requirements(deps, be._requirements(("core", "cloud"))) == []
    ready = be.find_ready(SOURCE_ROOT, ("core", "cloud"))
    assert ready is not None and ready["source"] in {"sibling:_deps", "current-interpreter", "runtime-cache"}


def test_first_run_installs_once_into_writable_dir_then_skips(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    runtime = tmp_path / "writable_runtime"
    monkeypatch.setenv("TAS_RUNTIME_DIR", str(runtime))
    monkeypatch.delenv("TAS_DEPS_DIR", raising=False)
    monkeypatch.setenv("PYTHONPATH", "")
    monkeypatch.setattr(sys, "path", list(sys.path))
    base = be._runtime_base(repo)
    deps = be._deps_dir(repo, base)
    marker = deps / ".fake-installed"
    calls = []

    def fake_missing(path, requirements):
        if path is None:
            return ["current interpreter missing for test"]
        path = be.Path(path)
        if path == deps and marker.is_file():
            return []
        return ["missing for test"]

    def fake_install(repo_arg, base_arg, deps_arg, reqs):
        calls.append((base_arg, deps_arg))
        deps_arg.mkdir(parents=True, exist_ok=True)
        marker.write_text("ok", encoding="utf-8")
        assert repo_arg == repo and base_arg == base and deps_arg == deps

    monkeypatch.setattr(be, "missing_requirements", fake_missing)
    monkeypatch.setattr(be, "_install_with_pip", fake_install)
    try:
        first = be.ensure_runtime(repo, groups=("core",), quiet=True)
        assert first["installed"] is True
        assert first["deps_dir"] == str(deps)
        assert first["source"] == "runtime-cache"
        assert len(calls) == 1
        assert marker.is_file()
        state = json.loads((base / "state.json").read_text(encoding="utf-8"))
        assert state["deps_dir"] == str(deps) and state["groups"] == ["core"]
        assert not (base / "bootstrap.lock").exists()
        # 第二次：环境就绪，只读探测直接返回，不再 pip
        second = be.ensure_runtime(repo, groups=("core",), quiet=True)
        assert second["installed"] is False
        assert second["deps_dir"] == str(deps)
        assert len(calls) == 1
    finally:
        os.environ.pop("TAS_ACTIVE_DEPS", None)


def test_auto_install_false_fails_without_writing(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.delenv("TAS_DEPS_DIR", raising=False)
    monkeypatch.setenv("TAS_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(be, "missing_requirements", lambda path, reqs: ["simulated missing"])
    with pytest.raises(be.BootstrapError) as exc:
        be.ensure_runtime(repo, auto_install=False)
    assert "auto_install=False" in str(exc.value)
    assert not (tmp_path / "runtime").exists()


def test_runtime_failure_exits_2_without_traceback(monkeypatch, capsys):
    def boom(_repo=None):
        raise be.BootstrapError("simulated install failure")

    monkeypatch.setattr(be, "activate_runtime", boom)
    with pytest.raises(SystemExit) as exc:
        be.activate_runtime_or_exit(SOURCE_ROOT)
    assert exc.value.code == 2
    assert "Python环境失败" in capsys.readouterr().err


def test_entrypoints_have_runtime_guard():
    for rel in (
        "analyze.py",
        "scripts/realtime_scan.py",
        "scripts/cloud_select.py",
        "scripts/tdx_local_scan.py",
        "scripts/tdx_financial_screen_all.py",
        "scripts/prefetch_long_history.py",
        "scripts/validate_financial_sources.py",
        "scripts/session_start.py",
        "scripts/auto_release.py",
        "scripts/publish_gitee.py",
        "scripts/remote_status.py",
        "scripts/versionctl.py",
        "scripts/cleanup.py",
    ):
        text = (SOURCE_ROOT / rel).read_text(encoding="utf-8")
        assert "activate_runtime_or_exit" in text, f"{rel} 缺少新终端自动安装依赖入口"
