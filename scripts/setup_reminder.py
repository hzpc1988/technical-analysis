#!/usr/bin/env python3
"""换机/新终端首次提醒：安装通达信并更新数据、配置 Gitee 令牌。

每个环境指纹只提醒一次，状态写克隆本地 .git/tas_runtime 或仓库外可写运行时目录；
同环境后续运行不重复输出，也不影响任何选股/分析功能。只报告是否已配置，不打印令牌。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _state_path(root: Path) -> tuple[Path, str]:
    from scripts import bootstrap_env

    fingerprint = bootstrap_env.environment_fingerprint(root)
    git_runtime = root / ".git" / "tas_runtime"
    if (root / ".git").is_dir():
        return git_runtime / f"setup-reminder-{fingerprint}.json", fingerprint
    base = bootstrap_env.runtime_state_dir(root, create=False)
    return base / f"setup-reminder-{fingerprint}.json", fingerprint


def token_configured(root: Path) -> tuple[bool, str]:
    """只判断是否配置/可解析；不读取、返回或打印令牌内容。"""
    try:
        from scripts.gitee_auth import parse_credential_text
    except Exception:  # noqa: BLE001
        return False, "无法导入凭据解析器"
    if (os.environ.get("GITEE_TOKEN") or "").strip():
        if (os.environ.get("GITEE_USER") or "").strip():
            return True, "环境变量 GITEE_USER/GITEE_TOKEN"
        return False, "只设置了 GITEE_TOKEN，缺少 GITEE_USER"
    try:
        payload = json.loads((root / "versioning.json").read_text(encoding="utf-8"))
        configured = str((((payload.get("publish") or {}).get("gitee") or {}).get("credential_file") or "")).strip()
    except (OSError, json.JSONDecodeError, AttributeError):
        return False, "versioning.json 无法读取"
    if not configured:
        return False, "未配置凭据文件"
    path = Path(configured)
    if not path.is_absolute():
        path = (root / path).resolve()
    if not path.is_file():
        return False, f"凭据文件不存在：{path}"
    try:
        parse_credential_text(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False, f"凭据文件格式无效或不可读：{path}"
    return True, f"凭据文件已配置：{path.name}"


def tdx_status() -> tuple[bool, Path]:
    """检测默认 TDX 目录是否像已安装且带行情/财务缓存；不验证数据新鲜度。"""
    root = Path(os.environ.get("TAS_TDX_ROOT") or r"D:\app\new_tdx64")
    ok = (root / "vipdoc").is_dir() and (root / "T0002" / "hq_cache" / "gbbq").is_file()
    return ok, root


def reminder_lines(root: Path) -> list[str]:
    token_ok, token_where = token_configured(root)
    tdx_ok, tdx_root = tdx_status()
    lines = ["[换机提示] 新环境首次初始化：以下两件事仍需人工确认（此提示本环境只出现一次）"]
    if tdx_ok:
        lines.append(
            f"  [通达信] 已发现 {tdx_root}；请确认已在通达信客户端下载更新最新行情/财务数据，"
            "数据过期会导致选股偏差。"
        )
    else:
        lines.append(
            f"  [需人工] 安装通达信并下载更新数据；默认路径未发现 {tdx_root}（应有 vipdoc 与 T0002/hq_cache/gbbq）。"
            "若装在别处，运行时加 --tdx-root <实际路径>。"
        )
    if token_ok:
        lines.append(f"  [Gitee令牌] 已配置（{token_where}）；本地只读使用无需写权限令牌，推送/发布时才需要有效令牌。")
    else:
        lines.append(
            f"  [需人工] Gitee 令牌尚未配置好（{token_where}）。只读安装/选股不需要写令牌；"
            "要推送或使用云端同步，请配置 GITEE_USER/GITEE_TOKEN，或运行 "
            "`python scripts/configure_gitee_token.py --source <私密文件>`。"
        )
    return lines


def maybe_remind(
    root: Path | str | None = None, *, force: bool = False, quiet: bool = False
) -> dict[str, Any]:
    root = Path(root).resolve() if root is not None else ROOT
    state_path, fingerprint = _state_path(root)
    if not force and state_path.is_file():
        return {"shown": False, "reason": "environment_already_reminded", "fingerprint": fingerprint,
                "state_path": str(state_path)}
    lines = reminder_lines(root)
    if not quiet:
        print("\n".join(lines), flush=True)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": 1, "fingerprint": fingerprint, "repo": str(root),
               "reminded_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S%z")}
    tmp = state_path.with_name(state_path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, state_path)
    return {"shown": True, "fingerprint": fingerprint, "state_path": str(state_path),
            "token_configured": token_configured(root)[0], "tdx_detected": tdx_status()[0],
            "lines": lines}


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="setup_reminder", description="换机首次人工事项提醒")
    parser.add_argument("--repo", default=str(ROOT))
    parser.add_argument("--force", action="store_true", help="忽略本环境已提醒标记")
    parser.add_argument("--lines-only", action="store_true", help="只打印提醒，不写状态")
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = Path(args.repo).resolve()
    if args.lines_only:
        print("\n".join(reminder_lines(root)))
        return 0
    result = maybe_remind(root, force=args.force)
    if not result.get("shown"):
        print("[OK] 当前环境已提醒过；同环境不重复。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
