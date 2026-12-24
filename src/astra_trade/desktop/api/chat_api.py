"""桌面端对话模式 HTTP API 客户端。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from astra_trade.common.utils.token import TOKEN_HEADER


class ChatApiClient:
    """封装 ``/api/chat/*`` REST 调用，复用桌面端后台地址与内部令牌。"""

    def __init__(self, base_url: str, token: str, *, timeout: float = 30.0) -> None:
        """创建对话 API 客户端。"""
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {TOKEN_HEADER: self._token}

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        with httpx.Client(timeout=self._timeout, trust_env=False) as client:
            resp = client.request(
                method,
                f"{self._base_url}{path}",
                headers=self._headers(),
                json=json_body,
                params=params,
            )
            resp.raise_for_status()
            return resp.json()

    def list_sessions(
        self, *, include_archived: bool = False, search: str = ""
    ) -> list[dict[str, Any]]:
        """列出会话列表。"""
        params: dict[str, Any] = {"include_archived": include_archived}
        if search:
            params["search"] = search
        data = self._request("GET", "/api/chat/sessions", params=params)
        return list(data) if isinstance(data, list) else []

    def create_session(
        self,
        *,
        title: str = "新对话",
        exchange_id: int = 0,
        account_id: int = 0,
        account_label: str = "",
        trade_env: str = "demo",
        model_id: str = "",
    ) -> dict[str, Any]:
        """创建会话。"""
        return dict(
            self._request(
                "POST",
                "/api/chat/sessions",
                json_body={
                    "title": title,
                    "exchange_id": exchange_id,
                    "account_id": account_id,
                    "account_label": account_label,
                    "trade_env": trade_env,
                    "model_id": model_id,
                },
            )
        )

    def get_session(self, session_id: str) -> dict[str, Any]:
        """读取会话详情（含消息、附件与导出记录）。"""
        return dict(self._request("GET", f"/api/chat/sessions/{session_id}"))

    def update_session(self, session_id: str, **fields: Any) -> dict[str, Any]:
        """更新会话标题/置顶/归档/模型。"""
        return dict(self._request("PUT", f"/api/chat/sessions/{session_id}", json_body=fields))

    def delete_session(self, session_id: str) -> dict[str, Any]:
        """删除会话。"""
        return dict(self._request("DELETE", f"/api/chat/sessions/{session_id}"))

    def send_message(
        self,
        session_id: str,
        content: str,
        *,
        attachment_ids: list[str] | None = None,
        model_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        """发送消息并触发流式生成（返回 ``run_id``）。"""
        body: dict[str, Any] = {"content": content, "attachment_ids": attachment_ids or []}
        if model_id:
            body["model_id"] = model_id
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        return dict(
            self._request("POST", f"/api/chat/sessions/{session_id}/messages", json_body=body)
        )

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        """停止进行中的对话轮次。"""
        return dict(self._request("POST", f"/api/chat/runs/{run_id}/cancel"))

    def upload_attachment(self, session_id: str, file_path: str | Path) -> dict[str, Any]:
        """上传本地文件作为会话附件。"""
        path = Path(file_path)
        with path.open("rb") as fh, httpx.Client(timeout=60.0, trust_env=False) as client:
            resp = client.post(
                f"{self._base_url}/api/chat/attachments",
                headers=self._headers(),
                data={"session_id": session_id},
                files={"file": (path.name, fh)},
            )
            resp.raise_for_status()
            return dict(resp.json())

    def get_export(self, export_id: str) -> dict[str, Any]:
        """读取导出物元数据。"""
        return dict(self._request("GET", f"/api/chat/exports/{export_id}"))

    def confirm_action(
        self,
        action_id: str,
        *,
        payload_hash: str,
        account_id: int = 0,
        trade_env: str = "demo",
        confirm_phrase: str = "",
        expected_live_phrase: str = "",
        allow_for_session: bool = False,
    ) -> dict[str, Any]:
        """人工确认并执行挂起提案。"""
        body: dict[str, Any] = {
            "payload_hash": payload_hash,
            "account_id": account_id,
            "trade_env": trade_env,
            "confirm_phrase": confirm_phrase,
            "expected_live_phrase": expected_live_phrase,
            "allow_for_session": allow_for_session,
        }
        return dict(self._request("POST", f"/api/chat/actions/{action_id}/confirm", json_body=body))

    def reject_action(self, action_id: str, *, reason: str = "") -> dict[str, Any]:
        """人工拒绝待确认提案。"""
        return dict(
            self._request(
                "POST",
                f"/api/chat/actions/{action_id}/reject",
                json_body={"reason": reason},
            )
        )

    def list_memories(self) -> list[dict[str, Any]]:
        """列出用户长期记忆。"""
        data = self._request("GET", "/api/chat/memories")
        return list(data) if isinstance(data, list) else []

    def create_memory(self, body: dict[str, Any]) -> dict[str, Any]:
        """新增一条长期记忆。"""
        return dict(self._request("POST", "/api/chat/memories", json_body=body))

    def update_memory(self, memory_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """更新指定长期记忆。"""
        return dict(self._request("PUT", f"/api/chat/memories/{memory_id}", json_body=body))

    def delete_memory(self, memory_id: str) -> dict[str, Any]:
        """删除指定长期记忆。"""
        return dict(self._request("DELETE", f"/api/chat/memories/{memory_id}"))

    def list_skills(self) -> list[dict[str, Any]]:
        """列出已安装的 Skill 清单。"""
        data = self._request("GET", "/api/skills")
        return list(data) if isinstance(data, list) else []

    def list_tool_sources(self) -> list[dict[str, Any]]:
        """列出已配置的外部 MCP 工具源清单。"""
        data = self._request("GET", "/api/tool-sources")
        return list(data) if isinstance(data, list) else []


__all__ = ["ChatApiClient"]
