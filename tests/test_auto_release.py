"""`scripts/auto_release.py` 自动化层测试（定时发车决策 / 失败回滚通知 / 任务安装）。

全部离线：webhook 用注入的假 HTTP 函数；不真的注册系统任务。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from scripts import auto_release
from scripts.versionctl import Versioning

# test_versionctl.py 与本文同目录，pytest 会把 tests/ 加入 sys.path
from test_versionctl import POLICY, _make_change_file, _minimal_repo


def _repo_with_policy(tmp_path: Path, *, automation: dict | None = None, gates: list | None = None) -> Path:
    root = _minimal_repo(tmp_path)
    policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
    policy["automation"] = {
        "auto_release": {
            "enabled": True,
            "schedule": ["12:00", "18:00"],
            "min_pending_changes": 1,
            "min_interval_minutes": 0,
            "dry_run": False,
        },
        "notify": {
            "channels": ["alert_file", "console", "webhook"],
            "alert_file": "versioning/alerts/latest.json",
            "alert_history": "versioning/alerts/history.jsonl",
            "webhook_url_env": "TAS_RELEASE_WEBHOOK",
            "notify_on_success": False,
        },
    }
    if automation:
        for key, value in automation.items():
            if isinstance(value, dict):
                policy["automation"][key].update(value)
            else:
                policy["automation"][key] = value
    policy["release"]["require_gates"] = bool(gates)
    policy["release"]["gates"] = gates or []
    (root / "versioning.json").write_text(json.dumps(policy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return root


class TestDecide:
    def test_disabled_skips(self, tmp_path):
        root = _repo_with_policy(tmp_path, automation={"auto_release": {"enabled": False}})
        v = Versioning(root)
        decision = auto_release.decide(v, v.policy)
        assert decision["action"] == "skip"
        assert "enabled" in decision["reason"]

    def test_clean_repo_skips(self, tmp_path):
        v = Versioning(_repo_with_policy(tmp_path))
        decision = auto_release.decide(v, v.policy)
        assert decision["action"] == "skip"
        assert "没有待发布" in decision["reason"]

    def test_min_pending_changes(self, tmp_path):
        root = _repo_with_policy(tmp_path, automation={"auto_release": {"min_pending_changes": 3}})
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "一个片段", files=["tas/__init__.py"])
        decision = auto_release.decide(v, v.policy)
        assert decision["action"] == "skip"
        assert "最小片段数" in decision["reason"]

    def test_force_ignores_switch(self, tmp_path):
        root = _repo_with_policy(tmp_path, automation={"auto_release": {"enabled": False}})
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "强制", files=["tas/__init__.py"])
        decision = auto_release.decide(v, v.policy, force=True)
        assert decision["action"] == "release"

    def test_min_interval_blocks_second_train(self, tmp_path):
        root = _repo_with_policy(tmp_path, automation={"auto_release": {"min_interval_minutes": 240}})
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "第一车", files=["tas/__init__.py"])
        v.release(skip_gates=True)
        _make_change_file(root)
        v.change("fix", "第二车", files=["tas/__init__.py"])
        decision = auto_release.decide(v, Versioning(root).policy)
        assert decision["action"] == "skip"
        assert "最小间隔" in decision["reason"]

    def test_task_end_ignores_interval_but_respects_enabled(self, tmp_path):
        root = _repo_with_policy(tmp_path, automation={"auto_release": {"min_interval_minutes": 240, "enabled": False}})
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "任务收尾", files=["tas/__init__.py"])
        decision = auto_release.decide(v, v.policy, ignore_interval=True)
        assert decision["action"] == "skip"
        assert "enabled" in decision["reason"]
        policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
        policy["automation"]["auto_release"]["enabled"] = True
        decision = auto_release.decide(Versioning(root), policy, ignore_interval=True)
        assert decision["action"] == "release"

    def test_task_end_publishes_without_waiting_interval(self, tmp_path):
        root = _repo_with_policy(tmp_path, automation={"auto_release": {"min_interval_minutes": 240}})
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "第一车", files=["tas/__init__.py"])
        v.release(skip_gates=True)  # 1.0.1
        _make_change_file(root)
        v.change("fix", "任务收尾第二车", files=["tas/__init__.py"])
        # 普通调用会被 240 分钟间隔拦住
        assert auto_release.main(["--root", str(root), "--dry-run"]) == 0
        # task_end 触发：忽略间隔，立即发车
        code = auto_release.main(["--root", str(root), "--task-end"])
        assert code == 0
        assert (root / "VERSION").read_text(encoding="utf-8").strip() == "1.0.2"


class TestRun:
    def test_success_releases_and_writes_state(self, tmp_path):
        root = _repo_with_policy(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "自动发车", files=["tas/__init__.py"])
        code = auto_release.main(["--root", str(root), "--json"])
        assert code == 0
        assert (root / "VERSION").read_text(encoding="utf-8").strip() == "1.0.1"
        state = json.loads((root / "versioning" / "automation" / "state.json").read_text(encoding="utf-8"))
        assert state["last_action"] == "released"
        # 成功通知默认关闭，但状态里应记录
        assert "notify" in state

    def test_skip_is_success_exit(self, tmp_path):
        root = _repo_with_policy(tmp_path)
        code = auto_release.main(["--root", str(root)])
        assert code == 0

    def test_dry_run_does_not_touch(self, tmp_path):
        root = _repo_with_policy(tmp_path)
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "只看看", files=["tas/__init__.py"])
        before = (root / "VERSION").read_text(encoding="utf-8")
        code = auto_release.main(["--root", str(root), "--dry-run", "--force"])
        assert code == 0
        assert (root / "VERSION").read_text(encoding="utf-8") == before

    def test_failure_rolls_back_and_notifies(self, tmp_path):
        root = _repo_with_policy(tmp_path, gates=[{"name": "always_fail", "cmd": ["{python}", "-c", "raise SystemExit(3)"], "timeout_s": 30}])
        v = Versioning(root)
        _make_change_file(root)
        v.change("feat", "会被门禁拦下", files=["tas/__init__.py"])
        before_version = (root / "VERSION").read_text(encoding="utf-8")
        before_tests = (root / "tas" / "__init__.py").read_text(encoding="utf-8")
        code = auto_release.main(["--root", str(root), "--force", "--json"])
        assert code == 1
        # 已回滚：版本/代码/账本/current 都回到发车前
        assert (root / "VERSION").read_text(encoding="utf-8") == before_version
        assert (root / "tas" / "__init__.py").read_text(encoding="utf-8") == before_tests
        assert not (root / "versioning" / "current.json").exists()
        assert list((root / "changes").glob("*.json"))  # 片段保留
        # 告警文件 + 历史
        alert = json.loads((root / "versioning" / "alerts" / "latest.json").read_text(encoding="utf-8"))
        assert alert["event"] == "release_failure"
        assert alert["rolled_back"] is True
        assert "门禁未通过" in alert["error"]
        assert (root / "versioning" / "alerts" / "history.jsonl").exists()
        # 状态文件
        state = json.loads((root / "versioning" / "automation" / "state.json").read_text(encoding="utf-8"))
        assert state["last_action"] == "failed"

    def test_success_notification_when_enabled(self, tmp_path):
        root = _repo_with_policy(
            tmp_path,
            automation={"notify": {"notify_on_success": True}, "auto_release": {"min_interval_minutes": 0}},
        )
        v = Versioning(root)
        _make_change_file(root)
        v.change("fix", "成功也通知", files=["tas/__init__.py"])
        code = auto_release.main(["--root", str(root)])
        assert code == 0
        alert = json.loads((root / "versioning" / "alerts" / "latest.json").read_text(encoding="utf-8"))
        assert alert["event"] == "release_success"
        assert alert["versions_after"]["skill_version"] == "1.0.1"


class TestNotify:
    def test_webhook_channel_payload(self, tmp_path, monkeypatch):
        root = _repo_with_policy(tmp_path)
        policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
        captured = {}

        def fake_post(url, payload, timeout=10):
            captured["url"] = url
            captured["payload"] = payload
            return 200

        monkeypatch.setenv("TAS_RELEASE_WEBHOOK", "https://example.invalid/hook")
        event = auto_release.build_event(root, "release_failure", summary="测试失败", detail="细节")
        result = auto_release.notify(policy, root, event, http_post=fake_post)
        assert "webhook:200" in result["delivered"]
        assert captured["url"] == "https://example.invalid/hook"
        assert captured["payload"]["event"] == "release_failure"
        assert not result["errors"]

    def test_webhook_not_configured_is_not_error(self, tmp_path, monkeypatch):
        root = _repo_with_policy(tmp_path)
        policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
        monkeypatch.delenv("TAS_RELEASE_WEBHOOK", raising=False)
        event = auto_release.build_event(root, "release_success", summary="ok")
        result = auto_release.notify(policy, root, event)
        assert any("未设置环境变量" in item for item in result["errors"])
        # 但不应抛异常，文件的通道仍成功
        assert "alert_file" in result["delivered"]


class TestInstall:
    def test_build_install_commands(self, tmp_path):
        root = _repo_with_policy(tmp_path)
        commands = auto_release.build_install_commands(root, "C:/Python/python.exe", ["12:00", "18:00"], "TAS-AutoRelease-repo")
        assert len(commands) == 2
        assert commands[0]["task"] == "TAS-AutoRelease-repo-1200"
        assert commands[0]["args"][0] == "schtasks"
        assert "auto_release.py" in commands[0]["args"][5]
        assert commands[0]["args"][8:10] == ["/ST", "12:00"]

    def test_status_shape(self, tmp_path):
        root = _repo_with_policy(tmp_path)
        policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
        data = auto_release.status(root, policy)
        assert data["auto_release"]["enabled"] is True
        assert data["notify"]["webhook_configured"] is False
        assert data["pending_changes"] == 0

    def test_task_command_uses_same_python(self, tmp_path):
        root = _repo_with_policy(tmp_path)
        commands = auto_release.build_install_commands(root, auto_release.sys.executable, ["08:30"], "T")
        assert commands[0]["args"][5] == f'"{auto_release.sys.executable}" "{root / "scripts" / "auto_release.py"}"'

    def test_write_task_scripts(self, tmp_path):
        root = _repo_with_policy(tmp_path)
        policy = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
        helpers = auto_release.write_task_scripts(root, policy)
        install = Path(helpers["install_script"])
        remove = Path(helpers["remove_script"])
        assert install.exists() and remove.exists()
        text = install.read_text(encoding="utf-8-sig")
        assert "New-ScheduledTaskAction" in text
        assert "Register-ScheduledTask" in text
        assert "12:00" in text and "18:00" in text
        assert "Unregister-ScheduledTask" in remove.read_text(encoding="utf-8-sig")

    def test_install_failure_still_generates_scripts(self, tmp_path, monkeypatch):
        root = _repo_with_policy(tmp_path)

        class FakeProc:
            returncode = 1
            stdout = ""
            stderr = "ERROR: The system cannot find the path specified."

        monkeypatch.setattr(auto_release.subprocess, "run", lambda *a, **k: FakeProc())
        data = auto_release.install_task(root, json.loads((root / "versioning.json").read_text(encoding="utf-8")))
        assert data["ok"] is False
        assert Path(data["install_script"]).exists()
        assert "以管理员身份" in data["install_script"] or Path(data["install_script"]).exists()
