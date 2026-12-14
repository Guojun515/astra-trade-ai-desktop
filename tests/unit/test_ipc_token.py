"""内部访问令牌测试。"""

from __future__ import annotations

from pathlib import Path

from astra_trade.libs.common.ipc.token import delete_token, ensure_token, read_token


def test_ensure_token_is_stable(tmp_path: Path) -> None:
    """验证令牌首次生成后重复调用保持稳定，且长度满足安全要求。"""
    path = tmp_path / "supervisor.token"
    first = ensure_token(path)
    second = ensure_token(path)

    assert first == second
    assert read_token(path) == first
    assert len(first) >= 32


def test_read_missing_token_returns_none(tmp_path: Path) -> None:
    """验证令牌文件不存在时读取返回 None。"""
    path = tmp_path / "missing.token"
    assert read_token(path) is None


def test_delete_token(tmp_path: Path) -> None:
    """验证删除令牌后再次读取返回 None。"""
    path = tmp_path / "supervisor.token"
    ensure_token(path)
    delete_token(path)
    assert read_token(path) is None
