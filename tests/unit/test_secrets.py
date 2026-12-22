"""本地凭证加密测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from astra_trade.backend.infra.security.secrets import SecretBox, SecretError, mask_secret


def test_secret_box_roundtrip(tmp_path: Path) -> None:
    """验证密文可解密且不是明文。"""
    box = SecretBox(key_path=tmp_path / ".secret.key")
    token = box.encrypt("super-secret-key")
    assert "super-secret-key" not in token
    assert box.decrypt(token) == "super-secret-key"


def test_secret_key_file_is_reused(tmp_path: Path) -> None:
    """验证本地密钥文件在重启后复用。"""
    path = tmp_path / ".secret.key"
    first = SecretBox(key_path=path)
    token = first.encrypt("value")
    second = SecretBox(key_path=path)
    assert second.decrypt(token) == "value"
    assert path.exists()


def test_wrong_key_cannot_decrypt(tmp_path: Path) -> None:
    """验证密钥不匹配时明确失败。"""
    first = SecretBox(key_path=tmp_path / "a.key")
    token = first.encrypt("value")
    second = SecretBox(key_path=tmp_path / "b.key")
    with pytest.raises(SecretError):
        second.decrypt(token)


def test_mask_secret() -> None:
    """验证凭证掩码。"""
    assert mask_secret("abcdefghijkl") == "abcd****ijkl"
    assert mask_secret("1234") == "****"
