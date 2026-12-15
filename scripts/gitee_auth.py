#!/usr/bin/env python3
"""Gitee 凭据读取与认证头（纯标准库；任何错误都不输出令牌内容）。

凭据来源优先级：
  1. 环境变量 ``GITEE_TOKEN`` + ``GITEE_USER``；
  2. ``versioning.json.publish.gitee.credential_file`` 指向的本地文件；
     文件格式为一行 ``https://user:token@gitee.com`` 或 ``user:token``。

只读调用方（remote_status / remote_pull）传 ``allow_missing=True``：只有“根本没有配置
凭据（环境变量或 credential_file 都为空）”才退回匿名公共额度。一旦配置了凭据路径
但文件不存在/不可读/格式错误就明确报错，绝不静默退回匿名，避免凭据路径失联后再次
悄悄耗尽公共额度。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Mapping, Tuple


class GiteeAuthError(RuntimeError):
    """Gitee 凭据缺失、格式非法或不可读（消息中不包含令牌）。"""


def parse_credential_text(text: str) -> Tuple[str, str]:
    """解析 ``https://user:token@gitee.com``（或 ``user:token``）为 (user, token)。"""
    text = (text or "").strip()
    match = re.search(r"https://([^:]+):([^@]+)@gitee\.com", text)
    if match:
        return match.group(1), match.group(2)
    match = re.match(r"^([^:\s]+):(\S+)$", text)
    if match:
        return match.group(1), match.group(2)
    raise GiteeAuthError("凭据格式无法识别：期望 `https://user:token@gitee.com` 或 `user:token`（不打印内容）")


def _gitee_config(config: Mapping[str, Any]) -> Mapping[str, Any]:
    """接受完整 versioning.json，也接受其 publish.gitee 子对象。"""
    if not isinstance(config, Mapping):
        raise GiteeAuthError("Gitee 配置必须是对象")
    if "publish" in config:
        gitee = (config.get("publish") or {}).get("gitee")
        return gitee if isinstance(gitee, Mapping) else {}
    return config


def load_credentials(
    config: Mapping[str, Any],
    root: Path,
    *,
    allow_missing: bool = False,
    allow_missing_file: bool = False,
) -> Tuple[str, str, str]:
    """返回 (username, token, source)。source 为 env / file:<name> / anonymous。

    任何错误消息只含来源与路径，不回显令牌；allow_missing 只影响“未配置或文件不存在”。
    """
    gitee = _gitee_config(config)
    user = (os.environ.get("GITEE_USER") or "").strip()
    token = (os.environ.get("GITEE_TOKEN") or "").strip()
    if token:
        if not user:
            raise GiteeAuthError("已设置 GITEE_TOKEN，但缺少 GITEE_USER（Gitee 推送需要用户名）")
        return user, token, "env"
    credential_file = str(gitee.get("credential_file") or "").strip()
    if not credential_file:
        if allow_missing:
            return "", "", "anonymous"
        raise GiteeAuthError("没有凭据：请设置 GITEE_TOKEN/GITEE_USER，或在 versioning.json.publish.gitee.credential_file 指定")
    path = Path(credential_file)
    if not path.is_absolute():
        path = (Path(root) / path).resolve()
    if not path.exists():
        if allow_missing and allow_missing_file:
            # 只读的 remote_sync 安装副本没有写用途，也没有 _secrets：允许匿名公共额度。
            # 普通 Git clone/推送仍保持“配置了路径却缺失就失败关闭”。
            return "", "", "anonymous:installed-copy"
        hint = "；若确实要使用匿名公共低额度，请显式清空 credential_file（不推荐）" if allow_missing else ""
        raise GiteeAuthError(f"已配置凭据文件但不存在：{path}{hint}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GiteeAuthError(f"凭据文件不可读：{path}（{type(exc).__name__}）") from exc
    user, token = parse_credential_text(text)
    return user, token, f"file:{path.name}"


def authorization_headers(token: str) -> Dict[str, str]:
    """只返回认证请求头；不要记录/打印返回值。"""
    return {"Authorization": f"Bearer {token}"} if token else {}


__all__ = [
    "GiteeAuthError",
    "parse_credential_text",
    "load_credentials",
    "authorization_headers",
]
