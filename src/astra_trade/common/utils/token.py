"""Supervisor 内部访问令牌管理。

设计：
- Supervisor 启动时生成随机令牌，写入数据目录；
- 子进程、Launcher、Desktop 通过文件读取同一令牌；
- 所有管理 API 与健康检查都校验令牌，防止本机其他程序随意调用。
"""

from __future__ import annotations

import contextlib
import os
import secrets
from pathlib import Path

# 令牌熵：32 字节随机数，URL 安全编码。
TOKEN_ENTROPY_BYTES = 32

# 所有内部请求统一使用的令牌头。
TOKEN_HEADER = "X-Astra-Token"


def read_token(path: Path) -> str | None:
    """读取令牌文件；不存在或内容为空时返回 None。

    Args:
        path: 令牌文件路径。

    Returns:
        去掉首尾空白后的令牌；文件不存在或内容为空时返回 None。
    """
    try:
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return token or None


def ensure_token(path: Path) -> str:
    """读取已有令牌，不存在时生成并写入新令牌。

    Args:
        path: 令牌文件路径；父目录不存在时会自动创建。

    Returns:
        已存在或新生成的令牌字符串。
    """
    existing = read_token(path)
    if existing is not None:
        return existing

    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(TOKEN_ENTROPY_BYTES)
    path.write_text(token, encoding="utf-8")

    # POSIX 下收紧文件权限；Windows 暂不处理 ACL。
    if os.name != "nt":
        path.chmod(0o600)

    return token


def delete_token(path: Path) -> None:
    """删除令牌文件，Supervisor 正常退出时调用。

    Args:
        path: 令牌文件路径；文件不存在时忽略。
    """
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
