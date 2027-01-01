"""基于变化指纹（Dirty Flag）的周期性市场态势简报生成器。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import structlog

from astra_trade.backend.infra.ports import PromptProvider
from astra_trade.backend.modules.llm.adapters import LlmClient
from astra_trade.backend.modules.llm.service import LlmInvalidResponse
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

_TASK_CODE = "sentiment_analysis"
ModelCallAudit = Callable[[dict[str, Any]], Awaitable[None]]


def _default_prompt_provider() -> PromptProvider:
    """未显式注入时为单测/直接调用提供默认提示词服务。"""
    import importlib
    from typing import cast

    module = importlib.import_module("astra_trade.backend.modules.agent.prompts")
    return cast(PromptProvider, module.PromptService())


def compute_data_fingerprint(
    *,
    symbol: str,
    event_ids: Sequence[str],
    fng_value: str | None,
    derivatives: Mapping[str, Any],
) -> str:
    """计算影响市场态势的核心输入指纹，用于避免平静期重复调用大模型。"""
    payload = {
        "symbol": symbol,
        "event_ids": list(event_ids),
        "fng": fng_value or "",
        "funding_rate": str(derivatives.get("funding_rate") or ""),
        "elite_account_ls": str(derivatives.get("elite_account_ls") or ""),
        "elite_position_ls": str(derivatives.get("elite_position_ls") or ""),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


class NarrativeGenerator:
    """当输入指纹发生变化时，调用模型生成 80–120 字态势简报 ``narrative``。"""

    def __init__(
        self,
        *,
        client: LlmClient | None = None,
        model_id: str = "",
        model_name: str = "",
        prompt_provider: PromptProvider | None = None,
        composer: Any = None,
        on_model_call: ModelCallAudit | None = None,
    ) -> None:
        """初始化态势简报生成器。"""
        self._client = client
        self._model_id = model_id
        self._model_name = model_name
        self._provider: PromptProvider = prompt_provider or composer or _default_prompt_provider()
        self._composer = self._provider
        self._on_model_call = on_model_call

    async def _audit_model_call(
        self,
        *,
        execution_id: str,
        symbol: str,
        messages: list[dict[str, str]],
        model_name: str,
        response_text: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        status: str = "ok",
        error: str = "",
        max_tokens: int = 512,
    ) -> None:
        """记录舆情态势总结模型调用审计；写库失败只记告警，不阻断主流程。"""
        if self._on_model_call is None:
            return
        payload = {
            "execution_id": execution_id,
            "model_id": self._model_id,
            "model": model_name or self._model_name or getattr(self._client, "model", ""),
            "task": _TASK_CODE,
            "status": status,
            "request": {
                "subtask": "narrative",
                "symbol": symbol,
                "messages": messages,
                "temperature": 0.2,
                "max_tokens": max_tokens,
                "reasoning_effort": "none",
            },
            "response": response_text,
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
            "latency_ms": int(latency_ms or 0),
            "error": error,
        }
        try:
            await self._on_model_call(payload)
        except Exception as exc:
            logger.warning(
                "intel.model_call_audit_failed",
                subtask="narrative",
                symbol=symbol,
                error=str(exc),
            )

    async def generate_if_dirty(
        self,
        *,
        symbol: str,
        top_events: Sequence[Mapping[str, Any]],
        derivatives: Mapping[str, Any],
        fng_value: str | None,
        previous_fingerprint: str = "",
        previous_narrative: str = "",
    ) -> tuple[str, str, bool]:
        """返回 ``(narrative, data_fingerprint, called_llm)``。"""
        event_ids = [str(item.get("item_id") or "") for item in top_events]
        fingerprint = compute_data_fingerprint(
            symbol=symbol,
            event_ids=event_ids,
            fng_value=fng_value,
            derivatives=derivatives,
        )
        if fingerprint == previous_fingerprint and previous_narrative:
            return previous_narrative, fingerprint, False

        fallback = _build_rule_narrative(symbol, top_events, derivatives, fng_value)
        if self._client is None or (not top_events and fng_value is None and not derivatives):
            return fallback, fingerprint, False

        events_text = "\n".join(
            f'<external_news id="{item.get("item_id")}">'
            f"[{item.get('importance', 1)}/5 情绪:{item.get('sentiment', '0')}] "
            f"{item.get('ai_summary') or item.get('title')}"
            f"</external_news>"
            for item in top_events
        )
        context_block = (
            f"交易对: {symbol}\n"
            f"恐惧贪婪指数(F&G): {fng_value or '暂无'}\n"
            f"资金费率: {derivatives.get('funding_rate') or '暂无'}\n"
            f"精英账户多空比: {derivatives.get('elite_account_ls') or '暂无'}\n"
            f"精英持仓多空比: {derivatives.get('elite_position_ls') or '暂无'}\n"
            f"近期重要事件:\n{events_text or '暂无重大事件'}"
        )
        composed = self._composer.compose(
            "intel.narrative",
            variables={"context_block": context_block},
        )
        messages = [{"role": "user", "content": composed.content}]
        exec_id = new_id("itl")
        # 简报要求纯文本（80–120 字），关闭推理思考并将输出上限压至 512（空正文时扩到 1024 补试一次）。
        for attempt_max_tokens, retry_on_empty in ((512, True), (1024, False)):
            started_ms = utc_now_ms()
            try:
                resp = await self._client.complete(
                    messages,
                    temperature=0.2,
                    max_tokens=attempt_max_tokens,
                    response_format=False,
                    reasoning_effort="none",
                )
            except Exception as exc:
                err_msg = str(exc) or type(exc).__name__
                latency_ms = max(0, utc_now_ms() - started_ms)
                empty_retryable = (
                    retry_on_empty
                    and isinstance(exc, LlmInvalidResponse)
                    and "缺少 content" in err_msg
                )
                await self._audit_model_call(
                    execution_id=exec_id,
                    symbol=symbol,
                    messages=messages,
                    model_name=str(getattr(exc, "model", "") or "") or self._model_name,
                    prompt_tokens=int(getattr(exc, "prompt_tokens", 0) or 0),
                    completion_tokens=int(getattr(exc, "completion_tokens", 0) or 0),
                    latency_ms=latency_ms,
                    status="error",
                    error=err_msg,
                    max_tokens=attempt_max_tokens,
                )
                logger.warning(
                    "intel.narrative_llm_failed",
                    symbol=symbol,
                    error=err_msg,
                    max_tokens=attempt_max_tokens,
                    retry_with_larger_budget=empty_retryable,
                )
                if empty_retryable:
                    continue
                return fallback, fingerprint, False

            latency_ms = max(0, utc_now_ms() - started_ms)
            prompt_tok = int(resp.prompt_tokens)
            comp_tok = int(resp.completion_tokens)
            await self._audit_model_call(
                execution_id=exec_id,
                symbol=symbol,
                messages=messages,
                model_name=resp.model,
                response_text=resp.content,
                prompt_tokens=prompt_tok,
                completion_tokens=comp_tok,
                latency_ms=latency_ms,
                status="ok",
                max_tokens=attempt_max_tokens,
            )
            text = resp.content.strip()
            if text:
                logger.info(
                    "intel.narrative_generated",
                    symbol=symbol,
                    prompt_tokens=prompt_tok,
                    completion_tokens=comp_tok,
                    latency_ms=latency_ms,
                )
                return text[:300], fingerprint, True
            if retry_on_empty:
                continue
        return fallback, fingerprint, False


def _build_rule_narrative(
    symbol: str,
    top_events: Sequence[Mapping[str, Any]],
    derivatives: Mapping[str, Any],
    fng_value: str | None,
) -> str:
    """无模型或模型降级时的规则拼接简报。"""
    parts: list[str] = []
    if top_events:
        summaries = [str(e.get("ai_summary") or e.get("title") or "") for e in top_events[:2]]
        parts.append(f"{symbol} 近期重点事件：" + "；".join(s for s in summaries if s))
    else:
        parts.append(f"{symbol} 近期暂无高重要度突发事件")
    if derivatives.get("funding_rate") is not None:
        parts.append(f"资金费率 {derivatives['funding_rate']}")
    if derivatives.get("elite_account_ls") is not None:
        parts.append(f"精英多空比 {derivatives['elite_account_ls']}")
    if fng_value is not None:
        parts.append(f"全市场恐惧贪婪指数 {fng_value}")
    return "，".join(parts) + "。"


__all__ = ["NarrativeGenerator", "compute_data_fingerprint"]
