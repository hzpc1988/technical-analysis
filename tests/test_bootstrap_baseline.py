"""云端封存基线：封存/校验/从零恢复/篡改拒绝/不覆盖已有实时结果。"""
from __future__ import annotations

import hashlib
import json
import shutil

import pytest

from scripts import bootstrap_baseline as bb
from scripts import bootstrap_env as be

SOURCE_ROOT = bb.ROOT


def _write(path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _tiny_repo(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    policy = json.loads((SOURCE_ROOT / "scripts" / "cleanup_policy.json").read_text(encoding="utf-8"))
    policy["protected_reports"] = ["fin_screen_all"]
    (root / "scripts" / "cleanup_policy.json").write_text(
        json.dumps(policy, ensure_ascii=False), encoding="utf-8"
    )
    originals = {
        "reports/fin_screen_all/candidates.txt": "sh600519\nsz000001\n",
        "reports/fin_screen_all/financial_candidates.json": '{"total":10,"candidates":[]}\n',
        "reports/realtime/realtime_scan.json": '{"as_of":"20261214","hits":[]}\n',
        "reports/realtime/realtime_scan.csv": "a,b\n",
        "reports/realtime/realtime_scan.md": "# md\n",
        "reports/realtime/meta.json": "{}\n",
        "reports/realtime/current_full.json": '{"count":0}\n',
        "reports/realtime/baseline_17_2026-12-14.html": "<html>baseline</html>",
        "reports/realtime/old_2026-12-01.html": "<html>old</html>",
    }
    for rel, text in originals.items():
        _write(root / rel, text)
    return root, originals


def test_snapshot_verify_restore_from_empty_reports(tmp_path):
    root, originals = _tiny_repo(tmp_path)
    manifest = bb.snapshot_baseline(
        root, baseline_id="tiny-baseline", created_at="2026-12-15T00:00:00+00:00"
    )
    # baseline_files 只封存白名单目录 + 当前 realtime（不含旧日期 HTML）
    assert manifest["file_count"] == 8
    assert "reports/realtime/old_2026-12-01.html" not in manifest["files"]
    assert bb.verify_baseline(root)["ok"] is True
    shutil.rmtree(root / "reports")
    missing = bb.verify_baseline(root)
    assert missing["ok"] is False and len(missing["missing"]) == 8
    restored = bb.restore_baseline(root)
    assert restored["ok"] is True and restored["restored"] == 8
    assert bb.verify_baseline(root)["ok"] is True
    for rel, text in originals.items():
        target = root / rel
        if rel == "reports/realtime/old_2026-12-01.html":
            assert not target.exists()
        else:
            assert target.read_text(encoding="utf-8") == text
    # 归档是内容寻址校验：每个成员 SHA-256 与 manifest 一致
    manifest2 = bb.load_manifest(root)
    for rel, meta in manifest2["files"].items():
        assert hashlib.sha256((root / rel).read_bytes()).hexdigest() == meta["sha256"]


def test_restore_refuses_silent_overwrite_and_ensure_only_fills_missing(tmp_path):
    root, _originals = _tiny_repo(tmp_path)
    bb.snapshot_baseline(root, baseline_id="tiny-baseline")
    candidates = root / "reports" / "fin_screen_all" / "candidates.txt"
    candidates.write_text("new-live-data\n", encoding="utf-8")
    (root / "reports" / "realtime" / "realtime_scan.md").unlink()
    v = bb.verify_baseline(root)
    assert v["ok"] is False
    assert "reports/fin_screen_all/candidates.txt" in v["mismatched"]
    assert "reports/realtime/realtime_scan.md" in v["missing"]
    with pytest.raises(bb.BaselineError):
        bb.restore_baseline(root)
    # ensure 只补缺失，不覆盖现有候选
    assert candidates.read_text(encoding="utf-8") == "new-live-data\n"
    assert bb.ensure_baseline(root) == 1
    assert (root / "reports" / "realtime" / "realtime_scan.md").read_text(encoding="utf-8") == "# md\n"
    assert candidates.read_text(encoding="utf-8") == "new-live-data\n"
    # 显式 --force 才恢复成封存基线
    out = bb.restore_baseline(root, force=True)
    assert out["restored"] == 1
    assert bb.verify_baseline(root)["ok"] is True
    assert candidates.read_text(encoding="utf-8").startswith("sh600519")


def test_tampered_archive_or_path_traversal_rejected(tmp_path):
    root, _originals = _tiny_repo(tmp_path)
    manifest = bb.snapshot_baseline(root, baseline_id="tiny-baseline")
    archive = root / manifest["archive"]["path"]
    archive.write_bytes(archive.read_bytes() + b"tamper")
    with pytest.raises(bb.BaselineError):
        bb.verify_archive(root)
    with pytest.raises(bb.BaselineError):
        bb._safe_rel("../outside")
    with pytest.raises(bb.BaselineError):
        bb._safe_rel("reports/../outside")
    tampered = dict(manifest)
    tampered["files"] = dict(manifest["files"])
    tampered["files"]["../evil.txt"] = {"sha256": "0" * 64, "size": 1}
    bad_manifest = root / "bad_manifest.json"
    bad_manifest.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(bb.BaselineError):
        bb.load_manifest(root, bad_manifest)


def test_committed_cloud_baseline_archive_is_valid():
    """真实仓库封存包的门禁：只校验归档与清单，不依赖会变化的 live reports。"""
    manifest = bb.load_manifest(SOURCE_ROOT)
    assert manifest["schema"] == 1
    assert manifest["file_count"] >= 58
    result = bb.verify_archive(SOURCE_ROOT)
    assert result["ok"] is True
    assert result["file_count"] == manifest["file_count"]
    # 归档里必须含财务原始缓存和巨潮证据（否则不能证明是同批基线）
    names = set(manifest["files"])
    assert any(n.startswith("reports/tdx_financial_cache/gpcw") for n in names)
    assert any(n.startswith("reports/cninfo_parser_v2/") for n in names)
    assert any(n.startswith("reports/realtime/") and n.endswith(".html") for n in names)


def test_auto_rebuild_only_on_new_environment_then_manual_restore(tmp_path, monkeypatch):
    root, _originals = _tiny_repo(tmp_path / "case")
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("TAS_RUNTIME_DIR", str(runtime))
    bb.snapshot_baseline(root, baseline_id="tiny-baseline")
    shutil.rmtree(root / "reports")

    first = bb.initialize_environment_baseline(root, quiet=True)
    assert first["skipped"] is False and first["restored"] == 8
    assert bb.verify_baseline(root)["ok"] is True
    state_path = be.Path(first["state_path"])
    assert state_path.is_file()
    assert be.Path(first["state_path"]).is_relative_to(runtime)
    # 同一环境后续运行：只读跳过，不再扫描/恢复（即使某文件被手工删掉）
    target = root / "reports" / "realtime" / "realtime_scan.md"
    target.unlink()
    second = bb.initialize_environment_baseline(root, quiet=True)
    assert second["skipped"] is True and second["restored"] == 0
    assert not target.exists()
    # 手工 restore/ensure 随时可用
    assert bb.ensure_baseline(root) == 1 and target.is_file()
    # 换环境指纹（相当于换机/换 Python/换仓库路径）→ 首次运行重新触发
    target.unlink()
    monkeypatch.setattr(be, "environment_fingerprint", lambda _repo=None: "new-terminal-fingerprint")
    third = bb.initialize_environment_baseline(root, quiet=True)
    assert third["skipped"] is False and third["restored"] == 1
    assert target.is_file()
    assert bb.verify_baseline(root)["ok"] is True


def test_git_clone_identity_invalidates_state_for_fresh_reclone_same_path(tmp_path, monkeypatch):
    root, _originals = _tiny_repo(tmp_path / "clonecase")
    (root / ".git").mkdir()  # 模拟正常 git clone 的本地克隆实例目录
    monkeypatch.setenv("TAS_RUNTIME_DIR", str(tmp_path / "runtime"))
    bb.snapshot_baseline(root, baseline_id="tiny-baseline")
    shutil.rmtree(root / "reports")
    first = bb.initialize_environment_baseline(root, quiet=True)
    assert first["skipped"] is False and first["restored"] == 8
    assert be.Path(first["state_path"]).is_relative_to(root / ".git" / "tas_runtime")
    # 同一克隆实例只跳过，即便文件被删
    shutil.rmtree(root / "reports")
    second = bb.initialize_environment_baseline(root, quiet=True)
    assert second["skipped"] is True and not (root / "reports").exists()
    # 删除后重新 clone 到完全相同路径：新 .git 没有旧状态，必须自动重建
    shutil.rmtree(root / ".git")
    (root / ".git").mkdir()
    third = bb.initialize_environment_baseline(root, quiet=True)
    assert third["skipped"] is False and third["restored"] == 8
    assert bb.verify_baseline(root)["ok"] is True
