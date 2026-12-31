"""realtime_scan 原子发布回归：失败保留旧全套结果，成功替换并清除遗留 Markdown。"""
from __future__ import annotations

from pathlib import Path

import pytest

import scripts.realtime_scan as rs


FILES = ["realtime_scan.json", "meta.json", "current_full.json", "realtime_scan.csv", "report.html"]


def _write_set(directory: Path, value: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        (directory / name).write_text(value, encoding="utf-8")


def test_commit_staged_replaces_complete_report_set(tmp_path: Path):
    out_dir = tmp_path / "realtime"
    stage_dir = tmp_path / "stage"
    _write_set(out_dir, "old")
    _write_set(stage_dir, "new")

    rs._commit_staged(out_dir, stage_dir, "report.html")

    for name in FILES:
        assert (out_dir / name).read_text(encoding="utf-8") == "new"
        assert not (stage_dir / name).exists()


@pytest.mark.parametrize("failure", [OSError("injected replace failure"), KeyboardInterrupt()])
def test_commit_staged_rolls_back_when_replace_fails_midway(tmp_path: Path, monkeypatch, failure):
    out_dir = tmp_path / "realtime"
    stage_dir = tmp_path / "stage"
    _write_set(out_dir, "old")
    _write_set(stage_dir, "new")
    original_replace = rs.os.replace
    calls = {"count": 0}

    def flaky_replace(src, dst):
        calls["count"] += 1
        if calls["count"] == 7:  # 先备份 5 个旧文件，再替换 2 个新文件后失败
            raise failure
        return original_replace(src, dst)

    monkeypatch.setattr(rs.os, "replace", flaky_replace)
    with pytest.raises(type(failure)):
        rs._commit_staged(out_dir, stage_dir, "report.html")
    for name in FILES:
        assert (out_dir / name).read_text(encoding="utf-8") == "old"


def test_commit_staged_keeps_backup_when_rollback_itself_fails(tmp_path: Path, monkeypatch, capsys):
    out_dir = tmp_path / "realtime"
    stage_dir = tmp_path / "stage"
    _write_set(out_dir, "old")
    _write_set(stage_dir, "new")
    original_replace = rs.os.replace
    calls = {"count": 0}

    def flaky_replace(src, dst):
        calls["count"] += 1
        if calls["count"] in (7, 8):
            raise OSError("injected replace failure")
        return original_replace(src, dst)

    monkeypatch.setattr(rs.os, "replace", flaky_replace)
    with pytest.raises(OSError):
        rs._commit_staged(out_dir, stage_dir, "report.html")
    backups = list(tmp_path.glob(".realtime.backup-*"))
    assert len(backups) == 1
    assert (backups[0] / "realtime_scan.json").read_text(encoding="utf-8") == "old"
    assert "备份保留" in capsys.readouterr().err


def test_write_outputs_staging_failure_keeps_old_files_and_legacy_md(tmp_path: Path, monkeypatch):
    out_dir = tmp_path / "realtime"
    _write_set(out_dir, "old")
    (out_dir / "realtime_scan.md").write_text("legacy", encoding="utf-8")

    def broken_builder(root, stage_dir, result):
        (stage_dir / "partial.tmp").write_text("partial", encoding="utf-8")
        raise RuntimeError("injected build failure")

    monkeypatch.setattr(rs, "_build_staged_report", broken_builder)
    assert rs.write_outputs({"hit_count": 0, "meta": {}}, out_dir) is False
    for name in FILES:
        assert (out_dir / name).read_text(encoding="utf-8") == "old"
    assert (out_dir / "realtime_scan.md").read_text(encoding="utf-8") == "legacy"
    assert not list(tmp_path.glob(".realtime.staging-*"))
    assert not list(tmp_path.glob(".realtime.backup-*"))


def test_write_outputs_success_removes_legacy_md(tmp_path: Path, monkeypatch):
    out_dir = tmp_path / "realtime"
    _write_set(out_dir, "old")
    (out_dir / "realtime_scan.md").write_text("legacy", encoding="utf-8")

    def good_builder(root, stage_dir, result):
        stage_dir.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            (stage_dir / name).write_text("new", encoding="utf-8")
        return "report.html"

    monkeypatch.setattr(rs, "_build_staged_report", good_builder)
    assert rs.write_outputs({"hit_count": 0, "meta": {}}, out_dir) is True
    for name in FILES:
        assert (out_dir / name).read_text(encoding="utf-8") == "new"
    assert not (out_dir / "realtime_scan.md").exists()
    assert not list(tmp_path.glob(".realtime.staging-*"))
    assert not list(tmp_path.glob(".realtime.backup-*"))


def test_write_outputs_publishes_new_reports_when_legacy_md_is_locked(tmp_path: Path, monkeypatch, capsys):
    out_dir = tmp_path / "realtime"
    _write_set(out_dir, "old")
    (out_dir / "realtime_scan.md").write_text("legacy", encoding="utf-8")

    def good_builder(root, stage_dir, result):
        stage_dir.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            (stage_dir / name).write_text("new", encoding="utf-8")
        return "report.html"

    original_unlink = Path.unlink

    def locked_legacy_unlink(self, *args, **kwargs):
        if Path(self).name == "realtime_scan.md":
            raise PermissionError("legacy md is locked")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(rs, "_build_staged_report", good_builder)
    monkeypatch.setattr(Path, "unlink", locked_legacy_unlink)
    assert rs.write_outputs({"hit_count": 0, "meta": {}, "as_of": "20261216"}, out_dir) is True
    for name in FILES:
        assert (out_dir / name).read_text(encoding="utf-8") == "new"
    assert (out_dir / "realtime_scan.md").read_text(encoding="utf-8") == "legacy"
    assert "新报告已上线" in capsys.readouterr().err
    assert not list(tmp_path.glob(".realtime.staging-*"))
    assert not list(tmp_path.glob(".realtime.backup-*"))


def test_write_outputs_retires_stale_html_with_same_as_of(tmp_path: Path, monkeypatch):
    out_dir = tmp_path / "realtime"
    _write_set(out_dir, "old")
    old_name = "基础财务条件与技术条件选股_12只_2026-12-16.html"
    new_name = "基础财务条件与技术条件选股_13只_2026-12-16.html"
    (out_dir / old_name).write_text("old report", encoding="utf-8")
    (out_dir / "基础财务条件与技术条件选股_11只_2026-12-15.html").write_text("yesterday", encoding="utf-8")

    def builder(root, stage_dir, result):
        stage_dir.mkdir(parents=True, exist_ok=True)
        for name in FILES[:-1]:
            (stage_dir / name).write_text("new", encoding="utf-8")
        (stage_dir / new_name).write_text("new report", encoding="utf-8")
        return new_name

    monkeypatch.setattr(rs, "_build_staged_report", builder)
    assert rs.write_outputs({"hit_count": 0, "meta": {}, "as_of": "20261216"}, out_dir) is True
    assert not (out_dir / old_name).exists()
    assert (out_dir / new_name).read_text(encoding="utf-8") == "new report"
    assert (out_dir / "基础财务条件与技术条件选股_11只_2026-12-15.html").exists()
