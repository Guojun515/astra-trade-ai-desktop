"""工具源管理服务：汇总内置工具源与外部工具源的元数据与描述指纹。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any


class ToolSourceService:
    """维护工具源清单；内置源由工具注册表实时汇总，外部源由适配器注册。"""

    def __init__(self, descriptors_provider: Callable[[], list[dict[str, Any]]]) -> None:
        """绑定内置工具描述提供者。"""
        self._descriptors_provider = descriptors_provider
        self._external_sources: dict[str, dict[str, Any]] = {}

    def list_sources(self) -> list[dict[str, Any]]:
        """列出内置工具源与已注册的外部工具源。"""
        try:
            descriptors = self._descriptors_provider()
        except Exception:
            descriptors = []
        hashes = sorted(str(item.get("description_hash") or "") for item in descriptors)
        fingerprint = hashlib.sha256("".join(hashes).encode("utf-8")).hexdigest()[:32]
        builtin = {
            "source_id": "builtin",
            "kind": "builtin",
            "trust": "builtin",
            "enabled": True,
            "enabled_for": ["chat", "report"],
            "tool_count": len(descriptors),
            "description_hash": fingerprint,
        }
        return [builtin, *self._external_sources.values()]

    def register_external_source(
        self,
        source_id: str,
        *,
        kind: str,
        tool_count: int,
        enabled: bool = True,
        enabled_for: tuple[str, ...] = ("chat",),
        description_hash: str = "",
    ) -> None:
        """登记一个外部工具源元数据（外部源默认仅对对话模式开放）。"""
        self._external_sources[source_id] = {
            "source_id": source_id,
            "kind": kind,
            "trust": "external",
            "enabled": enabled,
            "enabled_for": list(enabled_for),
            "tool_count": tool_count,
            "description_hash": description_hash,
        }

    def remove_external_source(self, source_id: str) -> bool:
        """移除外部工具源登记，返回是否存在。"""
        return self._external_sources.pop(source_id, None) is not None

    def source_snapshot(self) -> Mapping[str, dict[str, Any]]:
        """返回外部工具源快照（只读副本，供健康检查与测试使用）。"""
        return {key: dict(value) for key, value in self._external_sources.items()}

    @staticmethod
    def compute_description_hash(descriptors: list[dict[str, Any]]) -> str:
        """按工具描述列表计算聚合指纹。"""
        payload = json.dumps(
            sorted(
                (str(item.get("name") or ""), str(item.get("description_hash") or ""))
                for item in descriptors
            ),
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = ["ToolSourceService"]
