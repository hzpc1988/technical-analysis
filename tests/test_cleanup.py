"""本地清理规则：白名单、保留期、Git 跟踪保护、自动收尾的离线回归。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from scripts import cleanup


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _old(path: Path, when: float) -> None:
    """把目录树内所有条目都设为旧时间，目录放最后避免被文件写入刷新。"""
    entries = [path] + (sorted(path.rglob("*"), key=lambda p: len(p.parts), reverse=True) if path.is_dir() else [])
    for item in entries:
        os.utime(item, (when, when))


def _make_repo(tmp_path: Path) -> tuple[Path, float]:
    root = tmp_path / "repo"
    root.mkdir()
    now = time.time()
    old = now - 48 * 3600

    # reports：当前结果 + 白名单保护 + 已过保留期可清 + 新鲜文件不能清
    for name in ("realtime_scan.csv", "meta.json", "current_full.json"):
        _write(root / "reports" / "realtime" / name, "{}")
    legacy_md = _write(root / "reports" / "realtime" / "realtime_scan.md", "old markdown")
    _old(legacy_md, old)
    _write(root / "reports" / "realtime" / "realtime_scan.json", '{"as_of":"20261214"}')
    _write(root / "reports" / "realtime" / "2026-12-14.html", "current")
    _old(root / "reports" / "realtime" / "2026-12-14.html", old)
    _write(root / "reports" / "realtime" / "old_2026-12-01.html", "old")
    _old(root / "reports" / "realtime" / "old_2026-12-01.html", old)
    _write(root / "reports" / "realtime" / "_edge_profile" / "old.bin", "old")
    _old(root / "reports" / "realtime" / "_edge_profile", old)
    _write(root / "reports" / "realtime" / "fresh_preview.js", "fresh")
    _write(root / "reports" / "fin_screen_all" / "candidates.txt", "sh600000\n")
    _old(root / "reports" / "fin_screen_all", old)
    _write(root / "reports" / "tdx_financial_cache" / "gpcw.dat", "cache")
    _old(root / "reports" / "tdx_financial_cache", old)
    _write(root / "reports" / "old_trial" / "a.json", "old")
    _write(root / "reports" / "old_trial" / "nested" / "b.json", "old")
    _old(root / "reports" / "old_trial", old)
    _write(root / "reports" / "old_todo.html", "old")
    _old(root / "reports" / "old_todo.html", old)
    _write(root / "reports" / "mixed_trial" / "old.json", "old")
    _old(root / "reports" / "mixed_trial" / "old.json", old)
    _write(root / "reports" / "mixed_trial" / "new.json", "fresh")

    # 可再生字节码 / pytest 临时目录：不看年龄
    _write(root / "tas" / "__pycache__" / "module.cpython-313.pyc", "pyc")
    _write(root / ".pytest_tmp" / "probe" / "x.txt", "tmp")
    _write(root / "scripts" / "orphan.pyc", "pyc")

    # 根日志与 versioning 历史 sidecar：只清过期
    _write(root / "old.log", "old")
    _old(root / "old.log", old)
    _write(root / "fresh.log", "new")
    _write(root / "versioning" / "releases" / "old" / "git.json", "{}")
    _old(root / "versioning" / "releases" / "old" / "git.json", old)
    _write(root / "versioning" / "publish_state.json", "{}")
    _old(root / "versioning" / "publish_state.json", old)

    # 工作区根目录的旧 TAS 测试遗留：旧的可清，新的保留
    _write(tmp_path / "tas-report-test-old" / "x.txt", "old")
    _old(tmp_path / "tas-report-test-old", old)
    _write(tmp_path / "tas-clean-fresh" / "x.txt", "new")

    # 旧日志同时出现在跟踪集合中：必须被保护
    _write(root / "tracked_old.log", "old")
    _old(root / "tracked_old.log", old)
    return root, now


def _rels(items: list[cleanup.Item], root: Path) -> set[str]:
    return {cleanup._rel(item.path, root).replace("\\", "/") for item in items}


def test_plan_protects_whitelist_tracked_and_fresh_files(tmp_path: Path) -> None:
    root, now = _make_repo(tmp_path)
    tracked = {"tracked_old.log"}  # 仅作为纯函数输入，不需要真实仓库
    items = cleanup._collect_plan(root, cleanup.load_policy(), tracked, now=now)
    rels = _rels(items, root)
    assert rels == {
        "reports/realtime/old_2026-12-01.html",
        "reports/realtime/realtime_scan.md",
        "reports/realtime/_edge_profile",
        "reports/old_trial",
        "reports/old_todo.html",
        "tas/__pycache__",
        ".pytest_tmp",
        "scripts/orphan.pyc",
        "old.log",
        "versioning/releases/old/git.json",
        "../tas-report-test-old",
    }
    # 以下全部保留
    for kept in (
        "reports/realtime/realtime_scan.json",
        "reports/realtime/2026-12-14.html",
        "reports/realtime/fresh_preview.js",
        "reports/fin_screen_all/candidates.txt",
        "reports/tdx_financial_cache/gpcw.dat",
        "reports/mixed_trial/old.json",
        "reports/mixed_trial/new.json",
        "fresh.log",
        "versioning/publish_state.json",
        "tracked_old.log",
    ):
        assert kept not in rels
    # 工作区父目录下旧 TAS 前缀清理、新鲜的不清
    assert not any(rel.endswith("tas-clean-fresh") for rel in rels)
    # tracked_old.log 原本也命中 *.log，但因在跟踪集合中被保护，说明冲突检查生效
    assert "tracked_old.log" in tracked


def test_no_workspace_scan(tmp_path: Path) -> None:
    root, now = _make_repo(tmp_path)
    items = cleanup._collect_plan(
        root, cleanup.load_policy(), {"tracked_old.log"}, now=now, include_workspace=False
    )
    assert not any("tas-report-test-old" in cleanup._rel(i.path, root) for i in items)


def test_current_realtime_html_is_protected_even_when_old(tmp_path: Path) -> None:
    root, now = _make_repo(tmp_path)
    future = now + 10 * 24 * 3600
    items = cleanup._collect_plan(root, cleanup.load_policy(), {"tracked_old.log"}, now=future)
    rels = _rels(items, root)
    assert "reports/realtime/2026-12-14.html" not in rels
    assert "reports/realtime/old_2026-12-01.html" in rels


def test_apply_removes_only_plan_and_keeps_current_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, now = _make_repo(tmp_path)
    monkeypatch.setattr(cleanup, "tracked_paths", lambda _root: {"tracked_old.log"})
    rc = cleanup.run_cleanup(root, apply=True, quiet=True, now=now)
    assert rc == 0
    for gone in (
        "reports/realtime/old_2026-12-01.html",
        "reports/realtime/realtime_scan.md",
        "reports/realtime/_edge_profile",
        "reports/old_trial",
        "reports/old_todo.html",
        "tas/__pycache__",
        ".pytest_tmp",
        "scripts/orphan.pyc",
        "old.log",
        "versioning/releases/old/git.json",
        "tas-report-test-old",
    ):
        assert not (root / gone).exists() and not (tmp_path / gone).exists()
    for kept in (
        "reports/realtime/realtime_scan.json",
        "reports/realtime/2026-12-14.html",
        "reports/realtime/fresh_preview.js",
        "reports/fin_screen_all/candidates.txt",
        "reports/tdx_financial_cache/gpcw.dat",
        "reports/mixed_trial/old.json",
        "fresh.log",
        "versioning/publish_state.json",
        "tracked_old.log",
        "tas-clean-fresh",
    ):
        assert (root / kept).exists() or (tmp_path / kept).exists()
    # 第二次运行没有新候选（幂等）
    assert cleanup._collect_plan(root, cleanup.load_policy(), {"tracked_old.log"}, now=now) == []


def test_fail_closed_when_tracking_cannot_be_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, now = _make_repo(tmp_path)

    def _boom(_root: Path) -> set[str]:
        raise cleanup.CleanupError("无法核验 Git 跟踪清单")

    monkeypatch.setattr(cleanup, "tracked_paths", _boom)
    rc = cleanup.run_cleanup(root, apply=True, quiet=True, now=now)
    assert rc == 2
    assert "无法核验" in capsys.readouterr().err
    assert (root / "reports" / "old_todo.html").exists()


def test_tracked_directory_or_child_is_never_a_candidate(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    old = time.time() - 48 * 3600
    _write(root / "reports" / "old_trial" / "a.json", "old")
    _old(root / "reports" / "old_trial", old)
    _write(root / "reports" / "keepdir" / "__pycache__" / "x.pyc", "x")
    tracked = {"reports/old_trial/a.json", "reports/keepdir/__pycache__/x.pyc"}
    items = cleanup._collect_plan(root, cleanup.load_policy(), tracked, now=time.time(), include_workspace=False)
    assert items == []


def test_invalid_policy_and_bad_glob_are_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema": 1, "protected_reports": ["../escape"]}), encoding="utf-8")
    with pytest.raises(cleanup.CleanupError):
        cleanup.load_policy(bad)
    raw = json.loads(cleanup.POLICY_PATH.read_text(encoding="utf-8"))
    raw["grace_hours"] = -1
    bad.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(cleanup.CleanupError):
        cleanup.load_policy(bad)


def test_post_task_cleanup_never_raises(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def _boom(*_args: object, **_kwargs: object) -> int:
        raise OSError("模拟清理失败")

    monkeypatch.setattr(cleanup, "run_cleanup", _boom)
    cleanup.post_task_cleanup()
    assert "清理警告" in capsys.readouterr().err


def test_json_cli_is_machine_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _now = _make_repo(tmp_path)
    monkeypatch.setattr(cleanup, "tracked_paths", lambda _root: {"tracked_old.log"})
    rc = cleanup.main(["--root", str(root), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["applied"] is False
    assert payload["count"] == 11
    assert payload["failures"] == []
    assert any(item["path"] == "reports/old_todo.html" for item in payload["items"])
