"""本地凭证加密。

交易所 API Key/Secret、模型 API Key 只以密文保存到 SQLite。
加密主密钥优先取 ``ASTRA_SECRET_KEY``，否则使用本地文件
``data/.secret.key``（首次启动自动生成）。
"""

from __future__ import annotations

import base64
import contextlib
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from astra_trade.libs.common.config import get_settings
from astra_trade.libs.common.paths import data_dir


class SecretError(RuntimeError):
    """凭证加密/解密失败。"""


class SecretBox:
    """Fernet 凭证加密器。"""

    def __init__(self, key: str | bytes | None = None, *, key_path: Path | None = None) -> None:
        """创建加密器。

        Args:
            key: Fernet key；为空时从环境/本地密钥文件加载。
            key_path: 本地密钥文件路径。
        """
        self._key_path = key_path or (data_dir() / ".secret.key")
        self._fernet = Fernet(self._resolve_key(key))

    @classmethod
    def from_settings(cls) -> SecretBox:
        """使用应用配置创建加密器。"""
        settings = get_settings()
        return cls(settings.secret_key or None)

    def _resolve_key(self, key: str | bytes | None) -> bytes:
        """解析 Fernet key；不存在时生成本地密钥文件。"""
        if key:
            raw = key.encode("utf-8") if isinstance(key, str) else key
            try:
                Fernet(raw)
            except (ValueError, TypeError) as exc:
                raise SecretError("ASTRA_SECRET_KEY 不是合法的 Fernet 密钥") from exc
            return raw

        try:
            existing = self._key_path.read_text(encoding="utf-8").strip()
        except OSError:
            existing = ""
        if existing:
            try:
                Fernet(existing.encode("utf-8"))
            except (ValueError, TypeError) as exc:
                raise SecretError(f"本地密钥文件无效: {self._key_path}") from exc
            return existing.encode("utf-8")

        generated = Fernet.generate_key()
        self._key_path.parent.mkdir(parents=True, exist_ok=True)
        self._key_path.write_text(generated.decode("utf-8"), encoding="utf-8")
        with contextlib.suppress(OSError):
            os.chmod(self._key_path, 0o600)
        return generated

    def encrypt(self, value: str) -> str:
        """加密文本，返回 URL-safe Base64 密文。"""
        if not value:
            return ""
        return self._fernet.encrypt(value.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str) -> str:
        """解密密文。

        Raises:
            SecretError: 密文损坏或密钥不匹配。
        """
        if not token:
            return ""
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except (InvalidToken, ValueError, TypeError) as exc:
            raise SecretError("凭证解密失败，可能更换了本地密钥") from exc


def mask_secret(value: str) -> str:
    """生成凭证掩码，例如 ``abcd****wxyz``。"""
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}****{value[-4:]}"


def generate_fernet_key() -> str:
    """生成新的 Fernet 密钥字符串。"""
    return Fernet.generate_key().decode("utf-8")


def decode_fernet_key(value: str) -> bytes:
    """把 Fernet key 转换为 bytes，便于诊断。"""
    try:
        return base64.urlsafe_b64decode(value)
    except (ValueError, TypeError) as exc:
        raise SecretError("无效的 Fernet 密钥") from exc


__all__ = [
    "SecretBox",
    "SecretError",
    "decode_fernet_key",
    "generate_fernet_key",
    "mask_secret",
]
