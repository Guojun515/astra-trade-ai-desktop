"""``ChatRuntime`` 提案确认、拒绝与真实写操作执行混入。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.agent.chat.common import (
    ASK_ONLY_SETTING_KEYS,
    is_setting_change_blocked,
)
from astra_trade.backend.modules.agent.chat.service.action_service import (
    ActionStateError,
    ChatActionManager,
)
from astra_trade.backend.modules.agent.chat.service.chat_serializers import (
    _build_setup_setting_update,
    _read_setup_setting,
)
from astra_trade.backend.modules.agent.repository import SignalRepository
from astra_trade.backend.modules.llm.service import AgentConfigService
from astra_trade.backend.modules.system.service import record_config_change

logger = structlog.get_logger(__name__)


class ChatActionsMixin:
    """为 ``ChatRuntime`` 提供参数/方案修改执行与人工确认/拒绝能力。"""

    if TYPE_CHECKING:
        _session_factory: Any
        _trading_service_provider: Any
        action_manager: ChatActionManager

        def get_chat_settings(self) -> dict[str, Any]:
            """读取对话全局设置（由 ``ChatMemoriesMixin`` 提供）。"""
            ...

        async def save_chat_settings(self, body: Mapping[str, Any]) -> dict[str, Any]:
            """保存对话全局设置（由 ``ChatMemoriesMixin`` 提供）。"""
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
    ) -> dict[str, Any]:
        """校验并真实写入 ``risk.*`` / ``agent.*`` / ``setup.*`` / ``chat.*`` 配置项（硬禁 L4 项）。"""
        key = (config_key or "").strip()
        if is_setting_change_blocked(key):
            raise ValueError(f"安全底线禁止修改配置项: {key}")
        if key in ASK_ONLY_SETTING_KEYS and actor == "agent_chat_auto":
            raise ValueError(f"配置项 {key} 仅允许 ask 人工确认修改，禁止 auto 自动执行")
        provider = self._trading_service_provider
        trading_service = provider() if callable(provider) else provider
        old_value: Any = None
        saved_value: Any = new_value

        if key.startswith("risk."):
            field_name = key[len("risk.") :]
            if trading_service is None or not hasattr(trading_service, "update_risk_config"):
                raise ValueError("交易服务未挂载风控配置更新能力")
            current = await trading_service.get_risk_config()
            old_value = current.get(field_name)
            updated = await trading_service.update_risk_config(
                {field_name: new_value}, updated_by=actor
            )
            saved_value = updated.get(field_name, new_value)
        elif key.startswith("agent."):
            field_name = key[len("agent.") :]
            cfg_svc = AgentConfigService(self._session_factory)
            cfg = await cfg_svc.get()
            if not hasattr(cfg, field_name):
                raise ValueError(f"不支持的 Agent 配置项: {key}")
            old_value = getattr(cfg, field_name)
            coerced: Any = new_value
            if field_name == "enabled":
                coerced = bool(new_value)
            elif field_name == "max_tool_calls":
                coerced = max(1, int(new_value))
            elif field_name == "interval_seconds":
                from decimal import Decimal

                coerced = Decimal(str(new_value))
            elif field_name == "symbols":
                coerced = tuple(str(s).strip().upper() for s in (new_value or []) if str(s).strip())
            updated_cfg = await cfg_svc.save(replace(cfg, **{field_name: coerced}))
            saved_value = getattr(updated_cfg, field_name)
            if isinstance(saved_value, tuple):
                saved_value = list(saved_value)
        elif key.startswith("setup."):
            field_name = key[len("setup.") :]
            sig_repo = SignalRepository(self._session_factory)
            cur_setup = await sig_repo.get_setup_config(
                exchange_id=exchange_id, account_id=account_id
            )
            supported, old_value = _read_setup_setting(cur_setup, field_name)
            if not supported:
                raise ValueError(f"不支持的机会引擎配置项: {key}")
            updates = _build_setup_setting_update(cur_setup, field_name, new_value)
            if field_name in {"trend_timeframe", "structure_timeframe", "trigger_timeframe"}:
                tf_order = {"15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440, "1w": 10080}
                merged_tfs = {
                    "trend_timeframe": str(
                        updates.get("trend_timeframe") or cur_setup.get("trend_timeframe") or "1d"
                    ),
                    "structure_timeframe": str(
                        updates.get("structure_timeframe")
                        or cur_setup.get("structure_timeframe")
                        or "4h"
                    ),
                    "trigger_timeframe": str(
                        updates.get("trigger_timeframe")
                        or cur_setup.get("trigger_timeframe")
                        or "1h"
                    ),
                }
                t_m = tf_order.get(merged_tfs["trigger_timeframe"], 0)
                s_m = tf_order.get(merged_tfs["structure_timeframe"], 0)
                d_m = tf_order.get(merged_tfs["trend_timeframe"], 0)
                if not (0 < t_m < s_m <= d_m):
                    raise ValueError(
                        "周期层级须满足 触发周期 < 结构周期 ≤ 大势周期"
                        f"（当前: {merged_tfs['trigger_timeframe']} / "
                        f"{merged_tfs['structure_timeframe']} / {merged_tfs['trend_timeframe']}）"
                    )
            updated_setup = await sig_repo.update_setup_config(
                updates,
                exchange_id=exchange_id,
                account_id=account_id,
            )
            cycle = str(updated_setup.get("scan_profile") or "").strip().lower()
            cycle_pid = {
                "intraday": "builtin_intraday",
                "swing": "builtin_swing",
                "position": "builtin_position",
            }.get(cycle)
            if cycle_pid and field_name not in {"mode"}:
                try:
                    from astra_trade.backend.modules.trading.service import update_trading_profile

                    await update_trading_profile(
                        self._session_factory,
                        cycle_pid,
                        {"setup_params": updated_setup},
                    )
                except Exception:
                    logger.debug("chat.setup_profile_sync_skipped", profile_id=cycle_pid)
            _, saved_value = _read_setup_setting(updated_setup, field_name)
            if saved_value is None:
                saved_value = new_value
        elif key.startswith("chat."):
            field_name = key[len("chat.") :]
            cur_chat = self.get_chat_settings()
            old_value = cur_chat.get(field_name)
            updated_chat = await self.save_chat_settings({field_name: new_value})
            saved_value = updated_chat.get(field_name, new_value)
        else:
            raise ValueError(f"暂不支持通过对话修改配置项: {key}")

        change_log_id: int | None = None
        try:
            change_row = await record_config_change(
                key,
                old_value,
                saved_value,
                reason=reason or "对话模式调整配置",
                changed_by=actor,
            )
            if isinstance(change_row, Mapping) and change_row.get("id") is not None:
                change_log_id = int(change_row["id"])
        except Exception:
            logger.debug("chat.config_change_audit_skipped", config_key=key)
        return {
            "status": "applied",
            "config_key": key,
            "old_value": old_value,
            "new_value": saved_value,
            "change_log_id": change_log_id,
        }

    async def _apply_trading_profile_change(
        self,
        profile_id: str,
        *,
        reason: str = "",
        actor: str = "agent_chat",
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> dict[str, Any]:
        """联动应用交易方案的信号与风控风格参数（保留全部账户安全底线）。"""
        from astra_trade.backend.modules.trading.service import (
            FORBIDDEN_SAFETY_KEYS,
            get_trading_profile,
        )

        pid = (profile_id or "").strip()
        if not pid:
            raise ValueError("profile_id 不能为空")
        profile = await get_trading_profile(self._session_factory, pid)
        if profile is None:
            raise ValueError(f"交易方案不存在: {pid}")
        provider = self._trading_service_provider
        trading_service = provider() if callable(provider) else provider
        if trading_service is None or not hasattr(trading_service, "update_risk_config"):
            raise ValueError("交易服务未挂载风控配置更新能力")

        sig_repo = SignalRepository(self._session_factory)
        setup_updates = dict(profile["setup_params"])
        raw_gates = setup_updates.pop("gates", None)
        updated_setup = await sig_repo.update_setup_config(
            setup_updates, exchange_id=exchange_id, account_id=account_id
        )
        if isinstance(raw_gates, Mapping) and raw_gates:
            from astra_trade.backend.modules.agent.repository import GateRepository

            gate_repo = GateRepository(self._session_factory)
            await gate_repo.ensure_defaults(exchange_id=exchange_id, account_id=account_id)
            for gate_code, gcfg in raw_gates.items():
                if not isinstance(gcfg, Mapping):
                    continue
                await gate_repo.upsert_gate(
                    str(gate_code),
                    exchange_id=exchange_id,
                    account_id=account_id,
                    enabled=bool(gcfg["enabled"]) if "enabled" in gcfg else None,
                    params=gcfg.get("params") if isinstance(gcfg.get("params"), Mapping) else None,
                )

        risk_updates = {
            k: v for k, v in dict(profile["risk_params"]).items() if k not in FORBIDDEN_SAFETY_KEYS
        }
        updated_risk = await trading_service.update_risk_config(risk_updates, updated_by=actor)
        try:
            await record_config_change(
                "trading_profile.apply",
                None,
                pid,
                reason=reason or f"对话模式应用交易方案 {profile.get('name') or pid}",
                changed_by=actor,
            )
        except Exception:
            logger.debug("chat.profile_change_audit_skipped", profile_id=pid)
        return {
            "status": "applied",
            "profile": profile,
            "setup_config": updated_setup,
            "risk_config": updated_risk,
            "kept_safety_fields": sorted(FORBIDDEN_SAFETY_KEYS),
        }

    async def _execute_confirmed_action(
        self,
        _action_id: str,
        payload: Mapping[str, Any],
        *,
        action_type: str,
        account_id: int,
    ) -> dict[str, Any]:
        """人工点击确认后真实执行配置修改或策略写操作。"""
        if action_type == "propose_setting_change":
            if str(payload.get("_tool_name") or "") == "apply_trading_profile":
                return await self._apply_trading_profile_change(
                    str(payload.get("profile_id") or ""),
                    reason=str(payload.get("reason") or ""),
                    actor="chat_confirmed",
                    exchange_id=int(payload.get("exchange_id") or 0),
                    account_id=account_id,
                )
            return await self._apply_setting_change(
                str(payload.get("config_key") or ""),
                payload.get("new_value"),
                reason=str(payload.get("reason") or ""),
                actor="chat_confirmed",
                exchange_id=int(payload.get("exchange_id") or 0),
                account_id=account_id,
            )
        provider = self._trading_service_provider
        trading_service = provider() if callable(provider) else provider
        if trading_service is None:
            raise ActionStateError("交易服务不可用，无法执行策略操作")
        tool_name = str(payload.get("_tool_name") or "")
        tool_args = (
            dict(payload.get("args") or {})
            if isinstance(payload.get("args"), Mapping)
            else dict(payload)
        )
        if action_type == "propose_strategy" or tool_name == "create_strategy":
            return dict(await trading_service.create_strategy(tool_args))
        if action_type == "propose_close_position" or tool_name == "close_position":
            return dict(await trading_service.close_position(tool_args))
        if tool_name == "update_strategy":
            return dict(await trading_service.update_strategy(tool_args))
        if tool_name == "edit_strategy":
            return dict(await trading_service.edit_strategy(tool_args))
        if tool_name == "stop_strategy":
            return dict(
                await trading_service.stop_strategy(
                    str(tool_args.get("strategy_id") or ""),
                    reason=str(tool_args.get("reason") or "chat_confirmed_stop"),
                    exit_kind="chat_confirmed_stop",
                )
            )
        if tool_name == "execute_trade":
            return dict(await trading_service.execute_trade(tool_args))
        raise ActionStateError(f"暂不支持执行的提案类型: {action_type} ({tool_name})")

    async def confirm_action(
        self,
        action_id: str,
        body: Mapping[str, Any],
    ) -> dict[str, Any]:
        """人工确认并执行挂起提案（仅 UI 路由开放，严禁作为模型工具）。"""
        payload_hash = str(body.get("payload_hash") or "")
        confirm_phrase = str(body.get("confirm_phrase") or "")
        allow_for_session = bool(body.get("allow_for_session", False))
        current_account_id = int(body.get("account_id") or 0)
        current_trade_env = "live" if str(body.get("trade_env") or "demo") == "live" else "demo"
        expected_phrase = str(body.get("expected_live_phrase") or "")
        existing = self.action_manager.get(action_id)
        action_type = existing.action_type if existing is not None else ""

        async def _real_exec(act_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
            return await self._execute_confirmed_action(
                act_id,
                payload,
                action_type=action_type,
                account_id=current_account_id,
            )

        try:
            done = await self.action_manager.confirm_and_execute(
                action_id,
                payload_hash=payload_hash,
                current_account_id=current_account_id,
                current_trade_env=current_trade_env,
                expected_live_phrase=expected_phrase,
                confirm_phrase=confirm_phrase,
                allow_for_session=allow_for_session,
                executor=_real_exec,
            )
            return done.to_dict()
        except ActionStateError as exc:
            raise ValueError(str(exc)) from exc

    def reject_action(self, action_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """人工拒绝待确认提案。"""
        try:
            rec = self.action_manager.reject(action_id, reason=str(body.get("reason") or ""))
            return rec.to_dict()
        except ActionStateError as exc:
            raise ValueError(str(exc)) from exc


__all__ = ["ChatActionsMixin"]
