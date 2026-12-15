#!/usr/bin/env python3
"""auto_release.py —— 定时自动发车 + 失败自动回滚通知（版本管理 V2 自动化层）。

设计：**触发器与决策分离**。系统定时任务只负责“叫醒”本脚本；发不发车由
``versioning.json`` 的 ``automation.auto_release`` 配置 + 当前待发布片段决定。
这样改发车节奏只改配置，不改定时任务。

职责：

1. **决策**：开关是否启用、是否有待发布片段、是否满足最小片段数/最小间隔；
2. **执行**：调用 ``Versioning.release()``（发布本身已带门禁与**事务回滚**）；
3. **通知**：成功/失败写告警文件（latest + history）、console、可选 webhook；
   失败时附带“回滚是否成功 / 当前版本 / 待发布片段 / 门禁失败摘要 / 下一步建议”；
4. **安装**：``--install-task`` 注册每日定时任务（Windows schtasks；其它平台打印 cron）。

用法::

    python scripts/auto_release.py                    # 按配置决策并执行（定时任务调用这个）
    python scripts/auto_release.py --task-end        # 任务收尾触发：有改动就发，不等到点（推荐 AI 收尾）
    python scripts/auto_release.py --dry-run          # 只看决策，不动任何文件
    python scripts/auto_release.py --force            # 忽略开关与间隔（有片段就发）
    python scripts/auto_release.py --status           # 看状态（定时任务是否装、下次发车条件）
    python scripts/auto_release.py --install-task     # 注册每日 12:00 / 18:00 两班
    python scripts/auto_release.py --uninstall-task   # 删除已注册任务

退出码：0 成功或按策略跳过；1 发车失败（已回滚并已通知）；2 配置/用法错误。

通知 webhook 地址**只从环境变量读**（默认 ``TAS_RELEASE_WEBHOOK``），不写进仓库。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    from scripts.bootstrap_env import activate_runtime_or_exit
    activate_runtime_or_exit(ROOT)

from scripts.versionctl import (  # noqa: E402
    Versioning,
    VersioningError,
    now_iso,
    read_json,
    rel,
    write_json_atomic,
)

DEFAULT_WEBHOOK_ENV = "TAS_RELEASE_WEBHOOK"
STATE_DIR = "versioning/automation"


# ---------------------------------------------------------------------------
# 环境与状态
# ---------------------------------------------------------------------------
def prepare_env(root: Path) -> Dict[str, str]:
    """让门禁子进程能吃到工作区的 _deps（本机 pytest 装在那里）。

    定时任务通常没有登录 shell 的 PYTHONPATH；这里显式补上，**不改用户全局环境**。
    也可以通过环境变量 ``TAS_EXTRA_PYTHONPATH`` 追加。
    """
    env = os.environ.copy()
    extra: List[str] = []
    deps = root.parent / "_deps"
    if deps.is_dir():
        extra.append(str(deps))
    user_extra = env.get("TAS_EXTRA_PYTHONPATH", "").strip()
    if user_extra:
        extra.append(user_extra)
    if extra:
        existing = env.get("PYTHONPATH", "")
        parts = [part for part in extra + existing.split(os.pathsep) if part]
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(parts))
    for key in ("PYTHONPATH", "PYTHONIOENCODING"):
        if key in env:
            os.environ[key] = env[key]
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _state_path(root: Path, name: str) -> Path:
    return root / STATE_DIR / name


def load_state(root: Path) -> Dict[str, Any]:
    return read_json(_state_path(root, "state.json"), {}) or {}


def save_state(root: Path, payload: Dict[str, Any]) -> None:
    write_json_atomic(_state_path(root, "state.json"), payload)


def last_release_time(v: Versioning) -> str:
    current = read_json(v.current_path, {}) or {}
    train = current.get("train_id")
    if train:
        manifest = read_json(v.releases_dir / train / "manifest.json", {}) or {}
        if manifest.get("created_at"):
            return str(manifest["created_at"])
    for entry in reversed(v.load_ledger()):
        if entry.get("type") == "release":
            return str(entry.get("ts", ""))
    return ""


def _parse_ts(text: str) -> Optional[dt.datetime]:
    try:
        return dt.datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 决策：该不该发车
# ---------------------------------------------------------------------------
def decide(
    v: Versioning,
    policy: Dict[str, Any],
    *,
    force: bool = False,
    ignore_interval: bool = False,
) -> Dict[str, Any]:
    auto = (policy.get("automation") or {}).get("auto_release") or {}
    enabled = bool(auto.get("enabled", False))
    pending = len(v.pending_changes())
    base = {
        "enabled": enabled,
        "pending_changes": pending,
        "trigger_mode": str(auto.get("trigger_mode", "schedule")),
        "schedule": list(auto.get("schedule") or []),
        "min_pending_changes": int(auto.get("min_pending_changes", 1) or 1),
        "min_interval_minutes": int(auto.get("min_interval_minutes", 0) or 0),
        "last_release_time": last_release_time(v),
    }
    if not enabled and not force:
        return {**base, "action": "skip", "reason": "automation.auto_release.enabled=false（未启用；可用 --force 强制执行）"}
    if pending == 0:
        return {**base, "action": "skip", "reason": "没有待发布变更片段（干净状态，跳过）"}
    if not force and pending < base["min_pending_changes"]:
        return {**base, "action": "skip", "reason": f"待发布片段 {pending} < 最小片段数 {base['min_pending_changes']}"}
    if not force and not ignore_interval and base["min_interval_minutes"] > 0 and base["last_release_time"]:
        last = _parse_ts(base["last_release_time"])
        if last is not None:
            elapsed = (dt.datetime.now() - last).total_seconds()
            if elapsed < base["min_interval_minutes"] * 60:
                remain = int((base["min_interval_minutes"] * 60 - elapsed) // 60) + 1
                return {**base, "action": "skip", "reason": f"距上次发布 {int(elapsed // 60)} 分钟，未到最小间隔 {base['min_interval_minutes']} 分钟（还需约 {remain} 分钟）"}
    if ignore_interval and not force:
        base["interval_skipped"] = "task_end（任务收尾触发，不等待定时/最小间隔）"
    return {**base, "action": "release", "reason": "满足发车条件"}


# ---------------------------------------------------------------------------
# 通知
# ---------------------------------------------------------------------------
def _http_post(url: str, payload: Dict[str, Any], timeout: float = 10.0) -> int:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "TAS-AutoRelease/1.0"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 用户配置的 webhook
        return int(getattr(response, "status", 0) or 0)


def build_event(root: Path, event: str, **fields: Any) -> Dict[str, Any]:
    return {"schema": 1, "event": event, "ts": now_iso(), "repo": str(root), "repo_name": root.name, **fields}


def notify(
    policy: Dict[str, Any],
    root: Path,
    event: Dict[str, Any],
    *,
    http_post: Callable[..., int] = _http_post,
) -> Dict[str, Any]:
    """按配置发送通知；任何通道失败都不抛出（通知失败不能掩盖发布结果）。"""
    cfg = (policy.get("automation") or {}).get("notify") or {}
    channels = list(cfg.get("channels") or ["alert_file", "console"])
    delivered: List[str] = []
    errors: List[str] = []
    if "alert_file" in channels:
        try:
            latest = root / str(cfg.get("alert_file", "versioning/alerts/latest.json"))
            history = root / str(cfg.get("alert_history", "versioning/alerts/history.jsonl"))
            write_json_atomic(latest, event)
            history.parent.mkdir(parents=True, exist_ok=True)
            with open(history, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            delivered.append("alert_file")
        except Exception as exc:  # noqa: BLE001 - 通知通道失败只记录
            errors.append(f"alert_file: {type(exc).__name__}: {exc}")
    if "console" in channels:
        try:
            print(f"[通知] {event.get('event')}：{event.get('summary', '')}")
            if event.get("detail"):
                print(f"       {event['detail']}")
            for item in event.get("next_steps") or []:
                print(f"       - {item}")
            delivered.append("console")
        except Exception:  # noqa: BLE001
            errors.append("console: 输出失败")
    if "webhook" in channels:
        url = os.environ.get(str(cfg.get("webhook_url_env", DEFAULT_WEBHOOK_ENV)), "").strip()
        if not url:
            errors.append(f"webhook: 未设置环境变量 {cfg.get('webhook_url_env', DEFAULT_WEBHOOK_ENV)}（已跳过，不算失败）")
        else:
            try:
                status = http_post(url, event, timeout=float(cfg.get("webhook_timeout_s", 10)))
                delivered.append(f"webhook:{status}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"webhook: {type(exc).__name__}: {exc}")
    return {"delivered": delivered, "errors": errors}


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------
def _summary_versions(v: Versioning) -> Dict[str, Any]:
    return {
        "skill_version": v.skill_version(),
        "contract_version": v.contract_version(),
        "train_id": (read_json(v.current_path, {}) or {}).get("train_id", ""),
    }


def run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    prepare_env(root)
    try:
        v = Versioning(root)
    except VersioningError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 2
    policy = v.policy
    decision = decide(v, policy, force=args.force, ignore_interval=bool(getattr(args, "task_end", False)))
    notify_result: Dict[str, Any] = {"delivered": [], "errors": []}
    result: Dict[str, Any] = {"ok": True, "decision": decision}

    if args.dry_run or bool(((policy.get("automation") or {}).get("auto_release") or {}).get("dry_run", False)):
        result["dry_run"] = True
        _print_result(result, args.json)
        return 0
    if decision["action"] == "skip":
        result["action"] = "skip"
        result["reason"] = decision["reason"]
        save_state(root, {"ts": now_iso(), "last_action": "skip", "reason": decision["reason"], "versions": _summary_versions(v)})
        _print_result(result, args.json)
        return 0

    before = _summary_versions(v)
    print(f"[发车] 待发布片段 {decision['pending_changes']} 个，开始发布……")
    try:
        release_result = v.release(note=args.note or "auto-release：定时自动发车")
    except BaseException as exc:  # noqa: BLE001 - 发布失败必须回滚+通知
        error_text = f"{type(exc).__name__}: {exc}"
        verify_after = v.verify()
        versions_after = _summary_versions(v)
        rolled_back = versions_after.get("skill_version") == before.get("skill_version") and bool(verify_after.get("ok", False))
        event = build_event(
            root,
            "release_failure",
            summary=f"自动发车失败（已{'回滚' if rolled_back else '尝试回滚，请人工检查'}）：{error_text[:200]}",
            detail=f"发布前：v{before.get('skill_version')}；当前：v{versions_after.get('skill_version')}；待发布片段：{decision['pending_changes']}",
            error=error_text,
            versions_before=before,
            versions_after=versions_after,
            rolled_back=rolled_back,
            verify_after=verify_after,
            pending_changes=decision["pending_changes"],
            next_steps=[
                "查看 versioning/alerts/latest.json 与上面错误摘要",
                "修复后重跑 python scripts/versionctl.py verify --full 确认状态一致",
                "再次运行 python scripts/auto_release.py 或手动 release",
            ],
        )
        notify_result = notify(policy, root, event)
        save_state(root, {"ts": now_iso(), "last_action": "failed", "error": error_text, "versions_before": before, "versions_after": versions_after, "notify": notify_result})
        result.update({"ok": False, "action": "failed", "error": error_text, "rolled_back": rolled_back, "versions_before": before, "versions_after": versions_after, "notify": notify_result, "verify_after": verify_after})
        _print_result(result, args.json)
        return 1

    after = _summary_versions(v)
    event = build_event(
        root,
        "release_success",
        summary=f"自动发车成功：v{before.get('skill_version')} → v{after.get('skill_version')}（列车 {release_result.get('train_id')}）",
        detail=f"变更 {release_result.get('changes')} 片段 / {release_result.get('files')} 文件；门禁 " + "，".join(f"{g['name']}={'PASS' if g['ok'] else 'FAIL'}" for g in release_result.get("gates", [])),
        versions_before=before,
        versions_after=after,
        release=release_result,
    )
    if bool(((policy.get("automation") or {}).get("notify") or {}).get("notify_on_success", False)):
        notify_result = notify(policy, root, event)
    save_state(root, {"ts": now_iso(), "last_action": "released", "train_id": release_result.get("train_id"), "versions": after, "notify": notify_result})
    result.update({"ok": True, "action": "released", "release": release_result, "versions_before": before, "versions_after": after, "notify": notify_result})
    _print_result(result, args.json)
    return 0


def _print_result(result: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return
    decision = result.get("decision", {})
    if result.get("dry_run"):
        print(f"[dry-run] 决策：{decision.get('action')}（{decision.get('reason')}）")
        print(f"          待发布片段 {decision.get('pending_changes')}；最小间隔 {decision.get('min_interval_minutes')} 分钟；上次发布 {decision.get('last_release_time') or '—'}")
        return
    if result.get("action") == "skip":
        print(f"[跳过] {result.get('reason')}")
        return
    if result.get("action") == "released":
        rel_result = result.get("release", {})
        print(f"[完成] 列车 {rel_result.get('train_id')}：v{rel_result.get('skill_version')}（{rel_result.get('bump')}）")
        print(f"       片段 {rel_result.get('changes')} 个，文件 {rel_result.get('files')} 个")
        if result.get("notify"):
            print(f"       通知：{result['notify'].get('delivered')}；异常：{result['notify'].get('errors')}")
        return
    print(f"[失败] {result.get('error')}")
    print(f"       回滚：{'成功' if result.get('rolled_back') else '未确认，请人工检查'}；当前版本 v{result.get('versions_after', {}).get('skill_version')}")
    notify_result = result.get("notify") or {}
    print(f"       通知：{notify_result.get('delivered')}；异常：{notify_result.get('errors')}")


# ---------------------------------------------------------------------------
# 状态 / 安装定时任务
# ---------------------------------------------------------------------------
def status(root: Path, policy: Dict[str, Any]) -> Dict[str, Any]:
    v = Versioning(root)
    auto = (policy.get("automation") or {}).get("auto_release") or {}
    notify_cfg = (policy.get("automation") or {}).get("notify") or {}
    installed = read_json(_state_path(root, "installed.json"), {}) or {}
    state = load_state(root)
    webhook = os.environ.get(str(notify_cfg.get("webhook_url_env", DEFAULT_WEBHOOK_ENV)), "").strip()
    return {
        "repo": str(root),
        "skill_version": v.skill_version(),
        "current_train": (read_json(v.current_path, {}) or {}).get("train_id", ""),
        "pending_changes": len(v.pending_changes()),
        "auto_release": {
            "enabled": bool(auto.get("enabled", False)),
            "schedule": auto.get("schedule", []),
            "min_pending_changes": auto.get("min_pending_changes", 1),
            "min_interval_minutes": auto.get("min_interval_minutes", 0),
            "last_release_time": last_release_time(v),
        },
        "notify": {
            "channels": notify_cfg.get("channels", []),
            "webhook_env": notify_cfg.get("webhook_url_env", DEFAULT_WEBHOOK_ENV),
            "webhook_configured": bool(webhook),
            "notify_on_success": bool(notify_cfg.get("notify_on_success", False)),
            "alert_file": str(root / str(notify_cfg.get("alert_file", "versioning/alerts/latest.json"))),
        },
        "installed_tasks": installed.get("tasks", []),
        "last_run": state,
    }


def build_install_commands(root: Path, python: str, times: Sequence[str], prefix: str) -> List[Dict[str, Any]]:
    """生成 schtasks 命令（Windows）。返回 [{task, args}]，便于测试与人工执行。"""
    script = root / "scripts" / "auto_release.py"
    commands = []
    for clock in times:
        task = f"{prefix}-{clock.replace(':', '')}"
        tr = f'"{python}" "{script}"'
        commands.append(
            {
                "task": task,
                "args": ["schtasks", "/Create", "/TN", task, "/TR", tr, "/SC", "DAILY", "/ST", clock, "/F"],
            }
        )
    return commands


def write_task_scripts(root: Path, policy: Dict[str, Any], python: Optional[str] = None) -> Dict[str, Any]:
    """生成“一键安装/卸载定时任务”的 PowerShell 脚本。

    为什么要生成脚本：本机/沙箱可能没有任务计划程序权限（schtasks 报
    “The system cannot find the path specified”），但用户在正常桌面环境里
    右键“以管理员身份运行 PowerShell”执行一次即可完成注册——比手抄命令可靠。
    脚本写到 `versioning/automation/`（已 .gitignore，不进仓库）。
    """
    python = python or sys.executable
    auto = (policy.get("automation") or {}).get("auto_release") or {}
    times = [str(t) for t in (auto.get("schedule") or ["12:00", "18:00"])]
    prefix = f"TAS-AutoRelease-{root.name}"
    script = root / "scripts" / "auto_release.py"
    install_lines = [
        "# 由 scripts/auto_release.py 生成：注册 TAS 定时自动发车任务",
        "# 用法：右键“以管理员身份运行 PowerShell” → 执行本文件（或在该 PowerShell 中运行）",
        "$ErrorActionPreference = 'Stop'",
        "",
    ]
    remove_lines = [
        "# 由 scripts/auto_release.py 生成：删除 TAS 定时自动发车任务",
        "$ErrorActionPreference = 'SilentlyContinue'",
        "",
    ]
    for clock in times:
        task = f"{prefix}-{clock.replace(':', '')}"
        install_lines += [
            f"$action_{clock.replace(':', '')} = New-ScheduledTaskAction -Execute '{python}' -Argument '\"{script}\"' -WorkingDirectory '{root}'",
            f"$trigger_{clock.replace(':', '')} = New-ScheduledTaskTrigger -Daily -At '{clock}'",
            f"Register-ScheduledTask -TaskName '{task}' -Action $action_{clock.replace(':', '')} -Trigger $trigger_{clock.replace(':', '')} -Force",
            "",
        ]
        remove_lines.append(f"Unregister-ScheduledTask -TaskName '{task}' -Confirm:$false")
    script_dir = root / STATE_DIR
    install_path = script_dir / "install_tasks.ps1"
    remove_path = script_dir / "remove_tasks.ps1"
    script_dir.mkdir(parents=True, exist_ok=True)
    install_path.write_text("\n".join(install_lines), encoding="utf-8-sig", newline="\n")
    remove_path.write_text("\n".join(remove_lines) + "\n", encoding="utf-8-sig", newline="\n")
    return {
        "install_script": str(install_path),
        "remove_script": str(remove_path),
        "task_names": [f"{prefix}-{clock.replace(':', '')}" for clock in times],
        "working_directory": str(root),
    }


def install_task(root: Path, policy: Dict[str, Any], python: Optional[str] = None) -> Dict[str, Any]:
    python = python or sys.executable
    auto = (policy.get("automation") or {}).get("auto_release") or {}
    times = [str(t) for t in (auto.get("schedule") or ["12:00", "18:00"])]
    prefix = f"TAS-AutoRelease-{root.name}"
    commands = build_install_commands(root, python, times, prefix)
    helpers = write_task_scripts(root, policy, python)
    if os.name != "nt":
        cron_lines = [
            f"{clock.split(':')[1]} {clock.split(':')[0]} * * * cd {root} && {python} scripts/auto_release.py"
            for clock in times
        ]
        return {"ok": False, "reason": "非 Windows：请把以下行加入 crontab", "cron": cron_lines, "commands": commands, **helpers}
    results = []
    for item in commands:
        proc = subprocess.run(item["args"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        results.append({"task": item["task"], "ok": proc.returncode == 0, "stdout": (proc.stdout or "").strip()[-300:], "stderr": (proc.stderr or "").strip()[-300:]})
    ok = any(item["ok"] for item in results)
    if ok:
        write_json_atomic(_state_path(root, "installed.json"), {"ts": now_iso(), "python": python, "tasks": [item for item in results if item["ok"]], "all": results})
    return {"ok": ok, "tasks": results, "manual_commands": [f'{python} {root / "scripts" / "auto_release.py"}' for _ in times], **helpers}


def uninstall_task(root: Path) -> Dict[str, Any]:
    installed = read_json(_state_path(root, "installed.json"), {}) or {}
    tasks = [item.get("task") for item in installed.get("tasks", []) if item.get("task")]
    if os.name != "nt":
        return {"ok": False, "reason": "非 Windows：请手动删除 crontab 行", "tasks": tasks}
    results = []
    for task in tasks:
        proc = subprocess.run(["schtasks", "/Delete", "/TN", task, "/F"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        results.append({"task": task, "ok": proc.returncode == 0, "stderr": (proc.stderr or "").strip()[-200:]})
    if tasks and all(item["ok"] for item in results):
        try:
            _state_path(root, "installed.json").unlink()
        except OSError:
            pass
    return {"ok": bool(results) and all(item["ok"] for item in results), "tasks": results}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="auto_release", description="TAS 定时自动发车 + 失败回滚通知")
    parser.add_argument("--root", default=str(ROOT), help="仓库根（默认本脚本上级目录）")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    parser.add_argument("--dry-run", action="store_true", help="只看决策，不动文件")
    parser.add_argument("--force", action="store_true", help="忽略开关与间隔（有片段就发）")
    parser.add_argument("--task-end", action="store_true", help="任务收尾触发：有片段就发、不等最小间隔（仍尊重 enabled/最小片段数）；推荐 AI 收尾使用")
    parser.add_argument("--note", default="", help="本次发车的说明（默认 auto-release：定时自动发车）")
    parser.add_argument("--status", action="store_true", help="显示自动化状态")
    parser.add_argument("--install-task", action="store_true", help="注册每日定时任务（Windows schtasks）")
    parser.add_argument("--uninstall-task", action="store_true", help="删除已注册定时任务")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    try:
        policy = read_json(root / "versioning.json")
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[失败] 读取 versioning.json 失败：{exc}", file=sys.stderr)
        return 2
    if not isinstance(policy, dict):
        print("[失败] versioning.json 不是合法对象", file=sys.stderr)
        return 2
    if args.status:
        data = status(root, policy)
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        else:
            auto = data["auto_release"]
            print(f"仓库：{data['repo']}")
            print(f"技能 v{data['skill_version']} · 当前列车 {data['current_train'] or '—'} · 待发布片段 {data['pending_changes']}")
            print(f"自动发车：{'启用' if auto['enabled'] else '未启用'} · 班次 {auto['schedule']} · 最小间隔 {auto['min_interval_minutes']} 分钟 · 上次发布 {auto['last_release_time'] or '—'}")
            print(f"通知通道：{data['notify']['channels']} · webhook {'已配置' if data['notify']['webhook_configured'] else '未配置（' + data['notify']['webhook_env'] + '）'}")
            print(f"已注册任务：{data['installed_tasks'] or '无（可 --install-task）'}")
            print(f"最近一次自动运行：{data['last_run'].get('last_action') or '—'}")
        return 0
    if args.install_task:
        data = install_task(root, policy)
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        elif data.get("ok"):
            print(f"[完成] 已注册 {len([t for t in data['tasks'] if t['ok']])} 个定时任务：")
            for item in data["tasks"]:
                print(f"  - {item['task']}：{'成功' if item['ok'] else '失败：' + item.get('stderr', '')}")
        else:
            print("[提示] 自动注册未成功（本机/沙箱没有任务计划程序权限，属预期）。")
            print("已生成一键安装脚本，在正常桌面环境执行一次即可：")
            print(f"  {data.get('install_script')}")
            print("  用法：右键“以管理员身份运行 PowerShell”→ 执行该脚本；或打开“任务计划程序”手动导入。")
            print(f"  卸载脚本：{data.get('remove_script')}")
            for item in data.get("tasks", []):
                if not item["ok"]:
                    print(f"  失败详情 {item['task']}：{item.get('stderr', '')}")
            for line in data.get("cron") or []:
                print(f"  cron: {line}")
        return 0 if data.get("ok") else 0  # 安装失败不算仓库错误，给人工命令
    if args.uninstall_task:
        data = uninstall_task(root)
        print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else f"[完成] 卸载结果：{data}")
        return 0
    return run(args)


if __name__ == "__main__":
    _code = main()
    _argv = set(sys.argv[1:])
    _read_only = bool(_argv & {"--status", "--install-task", "--uninstall-task", "--dry-run"})
    if _code == 0 and not _read_only:
        try:
            from scripts.cleanup import post_task_cleanup
            post_task_cleanup()
        except Exception as _exc:  # noqa: BLE001
            print(f"[清理警告] {type(_exc).__name__}: {_exc}", file=sys.stderr)
    raise SystemExit(_code)
