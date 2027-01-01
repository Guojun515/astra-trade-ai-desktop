"""结构化参数/闸门调整提案执行与一键回滚服务。

安全边界：
- ``report`` 定时任务硬锁 ``<= L1``，绝不直接调用本服务；
- 仅允许白名单目标：``gate_config`` / ``setup_config`` / ``risk_config`` / ``trading_profile``；
- ``fee_rate`` 客观成本事实硬禁止经提案或 ``chat`` 修改；
- ``risk_per_trade_pct`` 仅允许 ``ask`` 人工确认修改，不可在 ``auto`` 模式下自动生效；
- 变更前快照自动写入 ``config_change_log``，支持一键回滚。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.infra.http import BadRequestError
from astra_trade.backend.modules.agent.auto.service import update_gate
from astra_trade.backend.modules.agent.chat.service.permission_service import (
    PermissionMode,
    evaluate_permission,
)
from astra_trade.backend.modules.agent.chat.service.report_service import (
    ReportNotFoundError,
    _derive_summary_status,
)
from astra_trade.backend.modules.agent.repository import ReportRepository
from astra_trade.backend.modules.system.service import (
    list_config_changes,
    record_config_change,
    rollback_config_change,
)

ALLOWED_PROPOSAL_TARGETS = frozenset(
    {"gate_config", "setup_config", "risk_config", "trading_profile"}
)
HARD_FORBIDDEN_FIELDS = frozenset(
    {
        "fee_rate",
        "api_key",
        "api_secret",
        "passphrase",
        "stop_loss_enabled",
        "global_stop",
        "enable_trading",
    }
)
ASK_ONLY_FIELDS = frozenset({"risk_per_trade_pct"})


class ProposalError(BadRequestError, ValueError):
    """提案校验失败、越权或状态不允许执行。"""


def _extract_field_name(raw_field: str) -> str:
    """提取路径末尾参数名（如 ``params.min_headroom_r`` -> ``min_headroom_r``）。"""
    return str(raw_field or "").strip().split(".")[-1]


def validate_proposal_security(
    proposal: Mapping[str, Any],
    *,
    permission_mode: PermissionMode = "ask",
    has_external_content: bool = False,
) -> None:
    """校验提案目标白名单、硬红线字段与权限档位约束。"""
    target = str(proposal.get("target") or "").strip()
    if target not in ALLOWED_PROPOSAL_TARGETS:
        raise ProposalError(f"禁止的提案目标: {target}")
    diffs = proposal.get("diff")
    if not isinstance(diffs, list) or not diffs:
        raise ProposalError("提案缺少有效的 diff 字段变更列表")
    for item in diffs:
        if not isinstance(item, Mapping):
            raise ProposalError("提案 diff 条目格式非法")
        field = _extract_field_name(str(item.get("field") or ""))
        if field in HARD_FORBIDDEN_FIELDS:
            raise ProposalError(f"硬红线禁止通过提案或对话修改字段: {field}")
        if field in ASK_ONLY_FIELDS and permission_mode == "auto":
            raise ProposalError(f"字段 {field} 仅允许 ask 人工确认修改，禁止 auto 自动执行")

    decision = evaluate_permission(
        mode=permission_mode,
        risk_level="L2",
        action_type="propose_setting_change",
        trust="builtin",
        has_external_content=has_external_content,
    )
    if decision.outcome == "deny":
        raise ProposalError(decision.reason)
    if permission_mode == "auto" and decision.downgraded_by_external:
        raise ProposalError(decision.reason)


async def decide_proposal(
    report_repo: ReportRepository,
    runtime: Any,
    *,
    run_id: str,
    proposal_id: str,
    action: str,
    target_account_id: int | None = None,
    exchange_id: int | None = None,
    changed_by: str = "user",
    reason: str = "report_confirm",
) -> dict[str, Any]:
    """人工确认应用或拒绝单条报告提案；确认应用后自动写入配置并留痕。"""
    run = await report_repo.get_run(run_id)
    if run is None:
        raise ReportNotFoundError(f"报告执行记录不存在: {run_id}")
    proposals: list[dict[str, Any]] = list(run.get("proposals") or [])
    idx = next(
        (i for i, p in enumerate(proposals) if str(p.get("proposal_id")) == proposal_id),
        None,
    )
    if idx is None:
        raise ReportNotFoundError(f"提案不存在: {proposal_id}")
    proposal = dict(proposals[idx])
    if str(proposal.get("status") or "pending") != "pending":
        raise ProposalError(f"提案状态不可操作: {proposal.get('status')}")

    if action == "reject":
        proposal["status"] = "rejected"
        proposals[idx] = proposal
        return (
            await report_repo.update_run(
                run_id,
                {"proposals": proposals, "proposal_status": _derive_summary_status(proposals)},
            )
            or {}
        )

    if action != "apply":
        raise ProposalError(f"未知提案动作: {action}")

    validate_proposal_security(proposal, permission_mode="ask")
    target = str(proposal["target"])
    raw_scope = proposal.get("scope")
    scope: Mapping[str, Any] = raw_scope if isinstance(raw_scope, Mapping) else {}
    ex_id = int(exchange_id if exchange_id is not None else scope.get("exchange_id") or 0)
    acc_id = int(
        target_account_id if target_account_id is not None else scope.get("account_id") or 0
    )

    change_log_id: int | None = None
    if target == "gate_config":
        gate_code = str(proposal.get("gate_code") or "").strip().upper()
        if not gate_code:
            raise ProposalError("target=gate_config 提案必须提供 gate_code")
        params_patch: dict[str, Any] = {}
        enabled_val: bool | None = None
        order_val: int | None = None
        for diff in proposal["diff"]:
            field = str(diff.get("field") or "")
            new_val = diff.get("new")
            if field == "enabled":
                enabled_val = bool(new_val)
            elif field == "priority_order":
                order_val = int(new_val)
            else:
                params_patch[_extract_field_name(field)] = new_val
        await update_gate(
            runtime,
            gate_code,
            enabled=enabled_val,
            priority_order=order_val,
            params=params_patch or None,
            exchange_id=ex_id,
            account_id=acc_id,
            changed_by=changed_by,
            reason=reason,
        )
        recent_changes = await list_config_changes(
            config_key=f"gate.{ex_id}.{acc_id}.{gate_code}", limit=1
        )
        if recent_changes and recent_changes[0].get("id") is not None:
            change_log_id = int(recent_changes[0]["id"])
    else:
        patch = {_extract_field_name(str(d["field"])): d.get("new") for d in proposal["diff"]}
        old_snap: dict[str, Any] = {
            _extract_field_name(str(d["field"])): d.get("old") for d in proposal["diff"]
        }
        if target == "setup_config":
            if runtime is None or getattr(runtime, "signal_repository", None) is None:
                raise ProposalError("运行时未注入 signal_repository，无法应用 setup_config 提案")
            sig_repo = runtime.signal_repository
            cur = await sig_repo.get_setup_config(exchange_id=ex_id, account_id=acc_id)
            old_snap = {k: cur.get(k) for k in patch}
            await sig_repo.update_setup_config(patch, exchange_id=ex_id, account_id=acc_id)
            reset = getattr(runtime, "reset_scanner_cache", None)
            if callable(reset):
                reset()
        elif target == "risk_config":
            trading_provider = getattr(runtime, "trading_service_for", None) or getattr(
                runtime, "_trading_service_provider", None
            )
            trading_svc = (
                trading_provider(acc_id) if callable(trading_provider) else trading_provider
            )
            if trading_svc is None or not hasattr(trading_svc, "update_risk_config"):
                raise ProposalError("运行时未注入交易风控服务，无法应用 risk_config 提案")
            cur_risk = await trading_svc.get_risk_config()
            old_snap = {k: cur_risk.get(k) for k in patch}
            await trading_svc.update_risk_config(patch, updated_by=changed_by)
        elif target == "trading_profile":
            sig_repo = getattr(runtime, "signal_repository", None)
            sf = getattr(sig_repo, "_session_factory", None) if sig_repo is not None else None
            if sf is None:
                raise ProposalError("运行时未注入数据库会话工厂，无法应用 trading_profile 提案")
            from astra_trade.backend.modules.trading.service import (
                get_trading_profile,
                update_trading_profile,
            )

            profile_id = str(scope.get("profile_id") or "").strip()
            if not profile_id:
                raise ProposalError("target=trading_profile 提案必须在 scope 中提供 profile_id")
            cur_prof = await get_trading_profile(sf, profile_id)
            if cur_prof is None:
                raise ProposalError(f"交易方案不存在: {profile_id}")
            old_snap = {k: cur_prof.get(k) for k in patch}
            await update_trading_profile(sf, profile_id, patch)
        change = await record_config_change(
            config_key=f"proposal.{target}.{ex_id}.{acc_id}.{proposal_id}",
            old_value=old_snap,
            new_value=patch,
            changed_by=changed_by,
            reason=reason,
        )
        raw_cid = change.get("id")
        change_log_id = int(raw_cid) if raw_cid is not None else None

    proposal["status"] = "applied"
    proposal["change_log_id"] = change_log_id
    proposals[idx] = proposal
    return (
        await report_repo.update_run(
            run_id,
            {"proposals": proposals, "proposal_status": _derive_summary_status(proposals)},
        )
        or {}
    )


async def rollback_proposal(
    report_repo: ReportRepository,
    *,
    run_id: str,
    proposal_id: str,
    rolled_back_by: str = "user",
) -> dict[str, Any]:
    """基于 ``change_log_id`` 一键回滚已应用的报告提案。"""
    run = await report_repo.get_run(run_id)
    if run is None:
        raise ReportNotFoundError(f"报告执行记录不存在: {run_id}")
    proposals: list[dict[str, Any]] = list(run.get("proposals") or [])
    idx = next(
        (i for i, p in enumerate(proposals) if str(p.get("proposal_id")) == proposal_id),
        None,
    )
    if idx is None:
        raise ReportNotFoundError(f"提案不存在: {proposal_id}")
    proposal = dict(proposals[idx])
    if proposal.get("status") != "applied":
        raise ProposalError(f"仅已应用的提案支持回滚，当前状态: {proposal.get('status')}")
    cid = proposal.get("change_log_id")
    if cid is None:
        raise ProposalError("该提案未关联 change_log_id，无法自动回滚")
    await rollback_config_change(int(cid), rolled_back_by=rolled_back_by)
    proposal["status"] = "rolled_back"
    proposals[idx] = proposal
    return (
        await report_repo.update_run(
            run_id,
            {"proposals": proposals, "proposal_status": _derive_summary_status(proposals)},
        )
        or {}
    )


def register_proposal_rollback_handler(runtime: Any) -> None:
    """为 ``proposal.<target>.*`` 变更留痕注册一键回滚处理器。"""
    from astra_trade.backend.modules.system.service import register_rollback_handler

    async def _rollback(config_key: str, old_value: Any) -> None:
        parts = config_key.split(".")
        if len(parts) < 5 or not isinstance(old_value, Mapping):
            raise ProposalError(f"无法回滚提案变更: {config_key}")
        target, ex_id, acc_id = parts[1], int(parts[2]), int(parts[3])
        if target == "setup_config":
            sig_repo = getattr(runtime, "signal_repository", None)
            if sig_repo is None:
                raise ProposalError("运行时未注入 signal_repository")
            await sig_repo.update_setup_config(
                dict(old_value), exchange_id=ex_id, account_id=acc_id
            )
            reset = getattr(runtime, "reset_scanner_cache", None)
            if callable(reset):
                reset()
        elif target == "risk_config":
            trading_provider = getattr(runtime, "trading_service_for", None) or getattr(
                runtime, "_trading_service_provider", None
            )
            trading_svc = (
                trading_provider(acc_id) if callable(trading_provider) else trading_provider
            )
            if trading_svc is None or not hasattr(trading_svc, "update_risk_config"):
                raise ProposalError("运行时未注入交易风控服务")
            await trading_svc.update_risk_config(dict(old_value), updated_by="rollback")
        else:
            raise ProposalError(f"暂不支持自动回滚目标: {target}")

    register_rollback_handler("proposal.", _rollback)


__all__ = [
    "ALLOWED_PROPOSAL_TARGETS",
    "ASK_ONLY_FIELDS",
    "HARD_FORBIDDEN_FIELDS",
    "ProposalError",
    "decide_proposal",
    "register_proposal_rollback_handler",
    "rollback_proposal",
    "validate_proposal_security",
]
