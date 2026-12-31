"""``ChatRuntime`` 模型解析与工具注册装配混入。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.agent.chat.common import L4_BLOCKED_SETTING_KEYS
from astra_trade.backend.modules.agent.chat.service.action_service import ChatActionManager
from astra_trade.backend.modules.agent.chat.service.chat_serializers import (
    _export_to_dict,
    _read_setup_setting,
)
from astra_trade.backend.modules.agent.chat.service.permission_service import ChatLimits
from astra_trade.backend.modules.agent.repository import (
    AgentRepository,
    ChatRepository,
    SignalRepository,
)
from astra_trade.backend.modules.agent.tools import ChatToolDeps, build_tool_registry
from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolError, ToolRegistry
from astra_trade.backend.modules.agent.tools.service import ToolService
from astra_trade.backend.modules.llm.adapters import ChatLlmClient
from astra_trade.backend.modules.llm.models.dto import AIModelConfig, AIProviderConfig
from astra_trade.backend.modules.llm.service import (
    AgentConfigService,
    ModelConfigService,
    ProviderConfigService,
    TaskBindingConfigService,
)
from astra_trade.backend.modules.system.service import validate_and_classify_setting
from astra_trade.common.domain.ai_tasks import TASK_CHAT

logger = structlog.get_logger(__name__)


class ChatToolsBuilderMixin:
    """为 ``ChatRuntime`` 提供模型客户端解析与按权限模式装配工具服务能力。"""

    if TYPE_CHECKING:
        _session_factory: Any
        _repo: ChatRepository
        _models: ModelConfigService
        _providers: ProviderConfigService
        _bindings: TaskBindingConfigService
        _client_factory: Callable[[AIProviderConfig, AIModelConfig], ChatLlmClient]
        _trading_service_provider: Any
        _intel_runtime: Any
        exports_dir: Path
        datasets_dir: Path
        limits: ChatLimits
        action_manager: ChatActionManager

        async def run_in_pool(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
            """在受限线程池中执行阻塞 IO（由 ``ChatRuntime`` 提供）。"""
            ...

        def get_chat_settings(self) -> dict[str, Any]:
            """读取对话全局设置（由 ``ChatMemoriesMixin`` 提供）。"""
            ...

        async def _apply_setting_change(
            self,
            config_key: str,
            new_value: Any,
            *,
            reason: str = "",
            actor: str = "agent_chat",
            exchange_id: int = 0,
            account_id: int = 0,
        ) -> dict[str, Any]: ...
        async def _apply_trading_profile_change(
            self,
            profile_id: str,
            *,
            reason: str = "",
            actor: str = "agent_chat",
            exchange_id: int = 0,
            account_id: int = 0,
        ) -> dict[str, Any]: ...

    async def _resolve_model_and_client(
        self, preferred_model_id: str = ""
    ) -> tuple[AIModelConfig, ChatLlmClient]:
        providers = {
            p.provider_id: p for p in await self._providers.list(include_secret=True) if p.enabled
        }
        if preferred_model_id:
            preferred = await self._models.get(preferred_model_id)
            if preferred is not None:
                if not preferred.enabled:
                    raise RuntimeError(f"所选模型已停用: {preferred.model_name}")
                prov = providers.get(preferred.provider_id)
                if prov is None:
                    raise RuntimeError(
                        f"所选模型所属供应商未启用，无法使用: {preferred.model_name}"
                    )
                return preferred, self._client_factory(prov, preferred)

        candidates: list[AIModelConfig] = []
        bindings = {b.task: b.model_id for b in await self._bindings.list()}
        chat_model_id = bindings.get(TASK_CHAT, "")
        if chat_model_id:
            bound = await self._models.get(chat_model_id)
            if bound is not None:
                candidates.append(bound)
        default_model = await self._models.get_default()
        if default_model is not None:
            candidates.append(default_model)
        candidates.extend(await self._models.list())

        seen: set[str] = set()
        for model in candidates:
            if model.model_id in seen:
                continue
            seen.add(model.model_id)
            if not model.enabled:
                continue
            prov = providers.get(model.provider_id)
            if prov is None:
                continue
            return model, self._client_factory(prov, model)
        raise RuntimeError("尚未配置可用的 AI 模型（请确保至少有一个已启用供应商及其下已启用模型）")

    def _build_tool_service(
        self,
        session_id: str,
        *,
        permission_mode: str = "read_only",
        account_id: int = 0,
        exchange_id: int = 0,
        trade_env: str = "demo",
    ) -> ToolService:
        provider = self._trading_service_provider
        trading_service = provider() if callable(provider) else provider

        async def _read_chunks(att_id: str, offset: int, limit: int) -> list[dict[str, Any]]:
            hits = await self._repo.list_attachment_chunks(att_id, offset=offset, limit=limit)
            return [
                {
                    "attachment_id": h.attachment_id,
                    "chunk_index": h.chunk_index,
                    "title": h.title,
                    "content": h.content,
                }
                for h in hits
            ]

        async def _search_chunks(
            sid: str, query: str, att_id: str | None, limit: int
        ) -> list[dict[str, Any]]:
            hits = await self._repo.search_attachment_chunks(
                session_id=sid or session_id,
                query=query,
                attachment_id=att_id,
                limit=limit,
            )
            return [
                {
                    "attachment_id": h.attachment_id,
                    "chunk_index": h.chunk_index,
                    "title": h.title,
                    "content": h.content,
                    "score": h.score,
                }
                for h in hits
            ]

        async def _resolve_dataset(dataset_id: str) -> Path | None:
            ds = await self._repo.get_dataset(dataset_id)
            return Path(ds.file_path) if ds is not None else None

        async def _record_export(meta: dict[str, Any]) -> dict[str, Any]:
            saved = await self._repo.save_export(
                export_id=str(meta.get("export_id") or "") or None,
                session_id=str(meta.get("session_id") or session_id),
                fmt=str(meta.get("format") or "csv"),
                title=str(meta.get("title") or "导出数据"),
                file_path=str(meta.get("file_path") or ""),
                size_bytes=int(meta.get("size_bytes") or 0),
                row_count=int(meta.get("row_count") or 0),
                redacted=bool(meta.get("redacted", True)),
            )
            return _export_to_dict(saved)

        async def _list_fills(sym: str, since_hours: int, limit: int) -> dict[str, Any]:
            if trading_service is None or not hasattr(trading_service, "list_fills_summary"):
                return {"summary": {}, "items": [], "error": "交易服务未挂载成交查询"}
            return dict(
                await trading_service.list_fills_summary(
                    symbol=sym,
                    since_hours=since_hours,
                    limit=limit,
                )
            )

        async def _get_strategy_history(sid: str, limit: int) -> dict[str, Any]:
            if trading_service is None or not hasattr(trading_service, "get_strategy_history"):
                return {"items": [], "error": "交易服务未挂载策略历史查询"}
            return dict(await trading_service.get_strategy_history(strategy_id=sid, limit=limit))

        async def _list_agent_decisions(sym: str, action: str, limit: int) -> dict[str, Any]:
            agent_repo = AgentRepository(self._session_factory)
            decisions = await agent_repo.list_decisions(
                symbol=sym or None,
                action=action or None,
                limit=limit,
            )
            executions = await agent_repo.list_executions(limit=min(30, limit))
            return {"decisions": decisions, "recent_executions": executions}

        async def _list_signals(
            sym: str,
            status: str,
            setup_type: str,
            include_outcomes: bool,
            limit: int,
            since_ms: int,
        ) -> dict[str, Any]:
            sig_repo = SignalRepository(self._session_factory)
            signals = await sig_repo.list_signals(
                symbol=sym or None,
                status=status or None,
                setup_type=setup_type or None,
                exchange_id=exchange_id or None,
                account_id=account_id or None,
                since_ms=since_ms or None,
                limit=limit,
            )
            by_status: dict[str, int] = {}
            by_setup: dict[str, int] = {}
            items: list[dict[str, Any]] = []
            for sig in signals:
                st = str(sig.get("status") or "unknown")
                by_status[st] = by_status.get(st, 0) + 1
                stp = str(sig.get("setup_type") or "unknown")
                by_setup[stp] = by_setup.get(stp, 0) + 1
                entry = dict(sig)
                if include_outcomes:
                    sid = str(sig.get("signal_id") or "")
                    entry["outcomes"] = await sig_repo.list_outcomes(sid) if sid else []
                items.append(entry)
            return {
                "summary": {
                    "count": len(items),
                    "by_status": by_status,
                    "by_setup_type": by_setup,
                },
                "items": items,
            }

        async def _get_agent_config_safe() -> dict[str, Any]:
            cfg_svc = AgentConfigService(self._session_factory)
            cfg = await cfg_svc.get()
            models = await self._models.list()
            bindings = {b.task: b.model_id for b in await self._bindings.list()}
            setup_cfg: dict[str, Any] = {}
            try:
                setup_cfg = await SignalRepository(self._session_factory).get_setup_config(
                    exchange_id=exchange_id, account_id=account_id
                )
            except Exception as exc:
                logger.debug("chat.setup_config_read_skipped", error=str(exc))
            return {
                "agent_config": {
                    "enabled": bool(cfg.enabled),
                    "interval_seconds": float(cfg.interval_seconds),
                    "symbols": list(cfg.symbols),
                    "trade_mode": str(cfg.trade_mode),
                    "max_tool_calls": int(cfg.max_tool_calls),
                },
                "setup_config": setup_cfg,
                "task_bindings": bindings,
                "models": [
                    {
                        "model_id": m.model_id,
                        "model_name": m.model_name,
                        "display_name": m.display_name,
                        "max_tokens": m.max_tokens,
                        "context_window": m.context_window,
                        "temperature": float(m.temperature),
                        "supports_tools": bool(m.supports_tools),
                        "supports_stream": bool(m.supports_stream),
                        "supports_vision": bool(m.supports_vision),
                        "enabled": bool(m.enabled),
                        "is_default": bool(m.is_default),
                    }
                    for m in models
                ],
                "chat_settings": self.get_chat_settings(),
            }

        async def _update_setting(config_key: str, new_value: Any, reason: str) -> dict[str, Any]:
            key = config_key.strip()
            if key in L4_BLOCKED_SETTING_KEYS or key in {"risk.max_leverage", "risk.global_stop"}:
                raise ToolError(f"安全底线禁止修改配置项: {key}")
            old_value: Any = None
            if key.startswith("risk.") and trading_service is not None:
                cur_r = await trading_service.get_risk_config()
                old_value = cur_r.get(key[len("risk.") :])
            elif key.startswith("agent."):
                cfg_cur = await AgentConfigService(self._session_factory).get()
                old_value = getattr(cfg_cur, key[len("agent.") :], None)
            elif key.startswith("setup."):
                cur_setup = await SignalRepository(self._session_factory).get_setup_config(
                    exchange_id=exchange_id, account_id=account_id
                )
                _, old_value = _read_setup_setting(cur_setup, key[len("setup.") :])
            elif key.startswith("chat."):
                old_value = self.get_chat_settings().get(key[len("chat.") :])
            risk_level = "L2"
            diff_dir = "tighten"
            try:
                cls_res = validate_and_classify_setting(key, old_value, new_value)
                risk_level = str(cls_res.get("risk_level") or "L2")
                if risk_level == "L4":
                    raise ToolError(f"L4 安全底线禁止修改配置项: {key}")
                diff_dir = str(
                    cls_res.get("diff_direction") or ("loosen" if risk_level == "L3" else "tighten")
                )
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            except KeyError:
                pass
            if permission_mode == "ask":
                rec = self.action_manager.propose(
                    session_id=session_id,
                    action_type="propose_setting_change",
                    risk_level=risk_level if risk_level in {"L1", "L2", "L3"} else "L2",  # type: ignore[arg-type]
                    payload={
                        "config_key": key,
                        "old_value": old_value,
                        "new_value": new_value,
                        "reason": reason,
                        "exchange_id": exchange_id,
                    },
                    preview={
                        "config_key": key,
                        "old_value": old_value,
                        "new_value": new_value,
                        "diff_direction": diff_dir,
                    },
                    exchange_id=exchange_id,
                    account_id=account_id,
                    trade_env=trade_env,
                    reason=reason or f"修改 {key}",
                )
                return {
                    "status": "pending_confirm",
                    "action_card": rec.to_dict(),
                    "message": "已生成确认卡片，请点击确认后生效",
                }
            return await self._apply_setting_change(
                key,
                new_value,
                reason=reason,
                actor="agent_chat_auto",
                exchange_id=exchange_id,
                account_id=account_id,
            )

        async def _list_trading_profiles() -> dict[str, Any]:
            from astra_trade.backend.modules.trading.service import (
                list_trading_profiles as _list_profiles_svc,
            )
            from astra_trade.backend.modules.trading.service import matches_profile

            items = await _list_profiles_svc(self._session_factory)
            matched_id: str | None = None
            try:
                cur_setup = await SignalRepository(self._session_factory).get_setup_config(
                    exchange_id=exchange_id, account_id=account_id
                )
                cur_risk = (
                    await trading_service.get_risk_config()
                    if trading_service is not None and hasattr(trading_service, "get_risk_config")
                    else None
                )
                for item in items:
                    if matches_profile(item, cur_setup, cur_risk):
                        matched_id = str(item["profile_id"])
                        break
            except Exception as exc:
                logger.debug("chat.trading_profile_match_skipped", error=str(exc))
            return {"items": items, "matched_profile_id": matched_id}

        async def _apply_trading_profile(profile_id: str, reason: str) -> dict[str, Any]:
            from astra_trade.backend.modules.trading.service import get_trading_profile

            pid = profile_id.strip()
            profile = await get_trading_profile(self._session_factory, pid)
            if profile is None:
                raise ToolError(f"交易方案不存在: {pid}")
            if permission_mode == "ask":
                rec = self.action_manager.propose(
                    session_id=session_id,
                    action_type="propose_setting_change",
                    risk_level="L3",
                    payload={
                        "_tool_name": "apply_trading_profile",
                        "profile_id": pid,
                        "reason": reason,
                        "exchange_id": exchange_id,
                    },
                    preview={
                        "profile_id": pid,
                        "profile_name": profile.get("name"),
                        "setup_params": profile.get("setup_params"),
                        "risk_params": profile.get("risk_params"),
                        "kept_safety_fields": [
                            "enable_trading",
                            "global_stop",
                            "stop_loss_enabled",
                            "max_leverage",
                            "max_total_position_amount",
                        ],
                    },
                    exchange_id=exchange_id,
                    account_id=account_id,
                    trade_env=trade_env,
                    reason=reason or f"应用交易方案 {profile.get('name') or pid}",
                )
                return {
                    "status": "pending_confirm",
                    "action_card": rec.to_dict(),
                    "message": "已生成方案切换确认卡片，请点击确认后生效",
                }
            return await self._apply_trading_profile_change(
                pid,
                reason=reason,
                actor="agent_chat_auto",
                exchange_id=exchange_id,
                account_id=account_id,
            )

        deps = ChatToolDeps(
            exports_dir=self.exports_dir,
            datasets_dir=self.datasets_dir,
            session_id_provider=lambda: session_id,
            read_attachment_chunks=_read_chunks,
            search_attachment_chunks=_search_chunks,
            resolve_dataset_path=_resolve_dataset,
            record_export=_record_export,
            intel_runtime=self._intel_runtime,
            run_in_pool=self.run_in_pool,
            list_fills=_list_fills,
            get_strategy_history=_get_strategy_history,
            list_agent_decisions=_list_agent_decisions,
            list_signals=_list_signals,
            get_agent_config_safe=_get_agent_config_safe,
            update_setting=_update_setting if permission_mode in {"ask", "auto"} else None,
            list_trading_profiles=_list_trading_profiles,
            apply_trading_profile=(
                _apply_trading_profile if permission_mode in {"ask", "auto"} else None
            ),
            mask_amounts_provider=lambda: bool(self.limits.privacy_mask_amounts),
        )
        registry = build_tool_registry(
            trading_service,
            intel_runtime=self._intel_runtime,
            chat_tool_deps=deps,
        )
        if permission_mode == "ask" or (permission_mode == "auto" and trade_env == "live"):
            wrapped = ToolRegistry()
            action_map = {
                "create_strategy": "propose_strategy",
                "close_position": "propose_close_position",
                "update_strategy": "propose_strategy_change",
                "edit_strategy": "propose_strategy_change",
                "stop_strategy": "propose_strategy_change",
                "execute_trade": "propose_strategy",
            }
            for tool in registry.definitions():
                if not tool.write or tool.name in {"update_setting", "apply_trading_profile"}:
                    wrapped.register(tool)
                    continue
                act_type = action_map.get(tool.name, "propose_strategy_change")

                def _make_proposal_handler(
                    tname: str,
                    atype: str,
                ) -> Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]:
                    async def _propose(args: Mapping[str, Any]) -> dict[str, Any]:
                        rec = self.action_manager.propose(
                            session_id=session_id,
                            action_type=atype,
                            risk_level="L3",
                            payload={"_tool_name": tname, "args": dict(args)},
                            preview={"tool_name": tname, **dict(args)},
                            exchange_id=exchange_id,
                            account_id=account_id,
                            trade_env=trade_env,
                            reason=str(args.get("reason") or f"执行 {tname}"),
                        )
                        return {
                            "status": "pending_confirm",
                            "action_card": rec.to_dict(),
                            "message": f"已生成 {tname} 确认卡片，请点击确认后生效",
                        }

                    return _propose

                wrapped.register(
                    ToolDefinition(
                        tool.name,
                        f"{tool.description}（当前需人工确认，调用后将生成确认卡片）",
                        _make_proposal_handler(tool.name, act_type),
                        write=True,
                        enabled_for=tool.enabled_for,
                        schema=tool.schema,
                    )
                )
            return ToolService(wrapped)
        return ToolService(registry)


__all__ = ["ChatToolsBuilderMixin"]
