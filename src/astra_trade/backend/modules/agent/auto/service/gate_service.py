"""账户级入场闸门独立配置服务（``gate_config``）。

设计原则：
- 元数据、分级与参数校验边界来自 ``market.service`` 中的 ``GATE_RULE_SPECS``；
- 全局公共参数（``fee_rate`` / ``risk_per_trade_pct``）仅只读回显，任何写入均硬拒绝；
- 每次修改自动留痕到 ``config_change_log``，并刷新 ``SetupScanner`` 缓存。
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.agent.auto.service.agent_api_service import _current_scope
from astra_trade.backend.modules.agent.models.dto import (
    GateItemDTO,
    GateListResponse,
    GateParamMetaDTO,
    GateSharedGlobalDTO,
)
from astra_trade.backend.modules.agent.repository import GateRepository
from astra_trade.backend.modules.market.service import (
    GATE_RULE_SPECS,
    GATE_SHARED_GLOBAL_KEYS,
    default_gate_params,
    get_gate_spec,
    validate_gate_params,
)
from astra_trade.backend.modules.system.service import record_config_change

_SHARED_GLOBAL_LABELS: dict[str, str] = {
    "fee_rate": "单边综合费率",
    "risk_per_trade_pct": "单笔风险占比",
}


class GateNotFoundError(LookupError):
    """未知闸门规则码。"""


class GateValidationError(ValueError):
    """闸门参数校验失败或尝试修改公共只读参数。"""


def _gate_repo(runtime: Any) -> GateRepository:
    """获取或构建绑定运行时会话工厂的 ``GateRepository``。"""
    repo = getattr(runtime, "gate_repository", None)
    if repo is not None:
        return repo  # type: ignore[no-any-return]
    session_factory = getattr(runtime.signal_repository, "_session_factory", None)
    if session_factory is None:
        raise RuntimeError("当前运行时未提供 gate_repository 或数据库会话工厂")
    return GateRepository(session_factory)


async def _resolve_scope(
    runtime: Any,
    exchange_id: int | None,
    account_id: int | None,
) -> tuple[int, int]:
    if exchange_id is not None and account_id is not None:
        return int(exchange_id), int(account_id)
    cur_ex, cur_acc = await _current_scope(runtime)
    return (
        int(exchange_id) if exchange_id is not None else cur_ex,
        int(account_id) if account_id is not None else cur_acc,
    )


async def _shared_global_values(
    runtime: Any,
    exchange_id: int,
    account_id: int,
) -> dict[str, float | str | None]:
    """从顶层 ``setup_config`` 读取只读公共全局参数当前值。"""
    values: dict[str, float | str | None] = {key: None for key in GATE_SHARED_GLOBAL_KEYS}
    with contextlib.suppress(Exception):
        setup_cfg = await runtime.signal_repository.get_setup_config(
            exchange_id=exchange_id, account_id=account_id
        )
        if isinstance(setup_cfg, Mapping):
            if setup_cfg.get("fee_rate") is not None:
                values["fee_rate"] = float(setup_cfg["fee_rate"])
            ov = setup_cfg.get("gate_overrides")
            if isinstance(ov, Mapping) and ov.get("risk_per_trade_pct") is not None:
                values["risk_per_trade_pct"] = float(ov["risk_per_trade_pct"])
            else:
                values["risk_per_trade_pct"] = 0.01
    return values


def _build_item(
    spec_code: str,
    row: Mapping[str, Any] | None,
    shared_values: Mapping[str, float | str | None],
) -> GateItemDTO:
    spec = get_gate_spec(spec_code)
    stored_params = row.get("params") if isinstance(row, Mapping) else None
    params_map = stored_params if isinstance(stored_params, Mapping) else {}
    return GateItemDTO(
        priority_order=int(row["priority_order"])
        if isinstance(row, Mapping) and row.get("priority_order") is not None
        else spec.priority_order,
        tier=spec.tier,
        gate_code=spec.code,
        name=spec.name,
        description=spec.description,
        default_enabled=spec.default_enabled,
        enabled=bool(row["enabled"])
        if isinstance(row, Mapping) and row.get("enabled") is not None
        else spec.default_enabled,
        shared_globals=[
            GateSharedGlobalDTO(
                key=key,
                label=_SHARED_GLOBAL_LABELS.get(key, key),
                value=shared_values.get(key),
                readonly=True,
            )
            for key in spec.shared_globals
        ],
        params=[
            GateParamMetaDTO(
                key=p.key,
                label=p.label,
                param_type=p.param_type,
                default=p.default,
                value=params_map.get(p.key, p.default),
                min_value=p.min_value,
                max_value=p.max_value,
                step=p.step,
                unit=p.unit,
                help_text=p.help_text,
            )
            for p in spec.params
        ],
        updated_at_ms=int(row.get("updated_at_ms") or 0) if isinstance(row, Mapping) else 0,
    )


def _reset_scanner_cache(runtime: Any) -> None:
    reset = getattr(runtime, "reset_scanner_cache", None)
    if callable(reset):
        reset()


async def list_gates(
    runtime: Any,
    *,
    exchange_id: int | None = None,
    account_id: int | None = None,
) -> GateListResponse:
    """按 ``priority_order``（``#1..#13``）返回账户级闸门配置列表（含元数据与只读全局值）。"""
    ex_id, acc_id = await _resolve_scope(runtime, exchange_id, account_id)
    repo = _gate_repo(runtime)
    await repo.ensure_defaults(exchange_id=ex_id, account_id=acc_id)
    rows = await repo.list_for_account(exchange_id=ex_id, account_id=acc_id)
    by_code = {str(row["gate_code"]): row for row in rows}
    shared_values = await _shared_global_values(runtime, ex_id, acc_id)
    items = [
        _build_item(spec.code, by_code.get(spec.code), shared_values) for spec in GATE_RULE_SPECS
    ]
    items.sort(key=lambda item: (item.priority_order, item.gate_code))
    return GateListResponse(
        exchange_id=ex_id,
        account_id=acc_id,
        shared_global_keys=sorted(GATE_SHARED_GLOBAL_KEYS),
        items=items,
    )


async def update_gate(
    runtime: Any,
    gate_code: str,
    *,
    enabled: bool | None = None,
    priority_order: int | None = None,
    params: Mapping[str, Any] | None = None,
    exchange_id: int | None = None,
    account_id: int | None = None,
    changed_by: str = "user",
    reason: str = "ui",
) -> GateItemDTO:
    """更新单条闸门的启停、排序或私有参数；硬拒绝夹带公共全局参数。"""
    try:
        spec = get_gate_spec(gate_code)
    except KeyError as exc:
        raise GateNotFoundError(str(exc)) from exc

    ex_id, acc_id = await _resolve_scope(runtime, exchange_id, account_id)
    repo = _gate_repo(runtime)
    await repo.ensure_defaults(exchange_id=ex_id, account_id=acc_id)
    old_row = await repo.get_for_account(spec.code, exchange_id=ex_id, account_id=acc_id)

    merged_params: dict[str, Any] | None = None
    if params is not None:
        # 先直接对入参校验，避免夹带的公共参数键被忽略或绕过。
        forbidden = sorted(key for key in params if key in GATE_SHARED_GLOBAL_KEYS)
        if forbidden:
            raise GateValidationError(
                f"闸门配置禁止修改公共全局参数（只读）: {', '.join(forbidden)}"
            )
        base = (
            dict(old_row.get("params") or {})
            if isinstance(old_row, Mapping) and isinstance(old_row.get("params"), Mapping)
            else default_gate_params(spec.code)
        )
        base.update(params)
        try:
            merged_params = validate_gate_params(spec.code, base)
        except ValueError as exc:
            raise GateValidationError(str(exc)) from exc

    new_row = await repo.upsert_gate(
        spec.code,
        exchange_id=ex_id,
        account_id=acc_id,
        enabled=enabled,
        priority_order=priority_order,
        params=merged_params,
    )
    with contextlib.suppress(Exception):
        await record_config_change(
            config_key=f"gate.{ex_id}.{acc_id}.{spec.code}",
            old_value=old_row,
            new_value=new_row,
            changed_by=changed_by,
            reason=reason,
        )
    _reset_scanner_cache(runtime)
    shared_values = await _shared_global_values(runtime, ex_id, acc_id)
    return _build_item(spec.code, new_row, shared_values)


def register_gate_rollback_handler(runtime: Any) -> None:
    """为 ``gate.*`` 变更留痕注册一键回滚处理器。"""
    from astra_trade.backend.modules.system.service import register_rollback_handler

    async def _rollback(config_key: str, old_value: Any) -> None:
        parts = config_key.split(".")
        if len(parts) != 4 or not isinstance(old_value, Mapping):
            raise GateValidationError(f"无法回滚闸门变更: {config_key}")
        ex_id, acc_id, code = int(parts[1]), int(parts[2]), parts[3]
        repo = _gate_repo(runtime)
        await repo.upsert_gate(
            code,
            exchange_id=ex_id,
            account_id=acc_id,
            enabled=bool(old_value.get("enabled", True)),
            priority_order=int(
                old_value.get("priority_order") or get_gate_spec(code).priority_order
            ),
            params=old_value.get("params")
            if isinstance(old_value.get("params"), Mapping)
            else None,
        )
        _reset_scanner_cache(runtime)

    register_rollback_handler("gate.", _rollback)


async def reset_gate(
    runtime: Any,
    gate_code: str,
    *,
    exchange_id: int | None = None,
    account_id: int | None = None,
    changed_by: str = "user",
) -> GateItemDTO:
    """将单条闸门恢复为 ``GATE_RULE_SPECS`` 出厂默认值。"""
    try:
        spec = get_gate_spec(gate_code)
    except KeyError as exc:
        raise GateNotFoundError(str(exc)) from exc
    return await update_gate(
        runtime,
        spec.code,
        enabled=spec.default_enabled,
        priority_order=spec.priority_order,
        params=default_gate_params(spec.code),
        exchange_id=exchange_id,
        account_id=account_id,
        changed_by=changed_by,
        reason="reset_default",
    )


__all__ = [
    "GateNotFoundError",
    "GateValidationError",
    "list_gates",
    "reset_gate",
    "update_gate",
]
