#!/usr/bin/env python3
"""从私密本地文件导入 Gitee 发布令牌到仓库外的私有凭据文件（不打印令牌）。

用法：
  python scripts/configure_gitee_token.py --source C:\\private\\gitee.txt
  python scripts/configure_gitee_token.py --source ... --user your-gitee-login

支持源文件格式：
  https://user:token@gitee.com
  user:token
  裸 token（必须同时给 --user 或设置 GITEE_USER）
目标默认取 versioning.json.publish.gitee.credential_file（相对仓库解析，仓库外）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]


class TokenConfigError(RuntimeError):
    pass


def parse_source(text: str, user: str = "") -> tuple[str, str]:
    raw = (text or "").strip()
    match = re.search(r"https://([^:]+):([^@]+)@gitee\.com", raw)
    if match:
        return match.group(1), match.group(2)
    match = re.match(r"^([^:\s]+):(\S+)$", raw)
    if match:
        return match.group(1), match.group(2)
    if raw and not re.search(r"\s", raw) and user.strip():
        return user.strip(), raw
    raise TokenConfigError(
        "令牌文件格式无法识别；请提供 `https://user:token@gitee.com`、`user:token`，"
        "或裸 token 并同时给 --user/GITEE_USER（不打印内容）"
    )


def destination(repo: Path, override: str = "") -> Path:
    if override:
        target = Path(override).expanduser()
    else:
        payload = json.loads((repo / "versioning.json").read_text(encoding="utf-8"))
        gitee = ((payload.get("publish") or {}).get("gitee") or {})
        configured = str(gitee.get("credential_file") or "").strip()
        if not configured:
            raise TokenConfigError("versioning.json 未配置 publish.gitee.credential_file")
        target = Path(configured)
    if not target.is_absolute():
        target = repo / target
    target = target.resolve()
    try:
        target.relative_to(repo.resolve())
    except ValueError:
        pass
    else:
        raise TokenConfigError("拒绝把凭据写入仓库跟踪目录；目标必须在仓库外")
    return target


def configure(repo: Path, source: Path | str, *, user: str = "", dest: str = "") -> Path:
    source = Path(source).expanduser()
    if not source.is_file():
        raise TokenConfigError(f"令牌源文件不存在：{source}")
    try:
        raw = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise TokenConfigError(f"令牌源文件不可读：{type(exc).__name__}") from exc
    username, token = parse_source(raw, user or os.environ.get("GITEE_USER", ""))
    target = destination(repo, dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = f"https://{username}:{token}@gitee.com\n"
    tmp = target.with_name(target.name + f".{os.getpid()}.tmp")
    try:
        with os.fdopen(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return target


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="configure_gitee_token", description="导入 Gitee 令牌到仓库外私有凭据文件")
    parser.add_argument("--repo", default=str(ROOT))
    parser.add_argument("--source", required=True, help="私密令牌源文件；token 不通过命令行传入")
    parser.add_argument("--user", default="", help="源文件仅含裸 token 时的 Gitee 用户名")
    parser.add_argument("--dest", default="", help="可选：目标私有凭据文件（必须在仓库外）")
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        target = configure(Path(args.repo).resolve(), args.source, user=args.user, dest=args.dest)
    except (TokenConfigError, OSError, json.JSONDecodeError) as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    print(f"[OK] Gitee 令牌已私密导入：{target}（值不显示、不写入仓库）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
