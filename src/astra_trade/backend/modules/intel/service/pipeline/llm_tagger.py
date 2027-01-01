"""LLM 批量新闻打标与一句话浓缩摘要生成器。"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import structlog

from astra_trade.backend.infra.ports import PromptProvider
from astra_trade.backend.modules.intel.repository import IntelRepository
from astra_trade.backend.modules.llm.adapters import LlmClient
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

_BATCH_SIZE = 20
_MAX_TAGGING_TOKENS = 512
_BODY_EXCERPT_LIMIT = 300
_TASK_CODE = "sentiment_analysis"
ModelCallAudit = Callable[[dict[str, Any]], Awaitable[None]]


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return cleaned


def _default_prompt_provider() -> PromptProvider:
    """未显式注入时为单测/直接调用提供默认提示词服务。"""
    import importlib
    from typing import cast

    module = importlib.import_module("astra_trade.backend.modules.agent.prompts")
    return cast(PromptProvider, module.PromptService())


class LlmTagger:
    """按批将高相关性新闻交由 ``sentiment_analysis`` 模型精标并生成 ``ai_summary``。"""

    def __init__(
        self,
        intel_repository: IntelRepository,
        *,
        client: LlmClient | None = None,
        model_id: str = "",
        model_name: str = "",
        prompt_provider: PromptProvider | None = None,
        composer: Any = None,
        daily_token_limit: int = 200_000,
        on_model_call: ModelCallAudit | None = None,
        enabled: bool = True,
    ) -> None:
        """初始化批量打标器（``client=None`` 或 ``enabled=False`` 时自动跳过，仅保留规则打分）。"""
        self._repo = intel_repository
        self._client = client
        self._model_id = model_id
        self._model_name = model_name
        self._provider: PromptProvider = prompt_provider or composer or _default_prompt_provider()
        self._composer = self._provider
        self._daily_token_limit = max(0, int(daily_token_limit))
        self._on_model_call = on_model_call
        self._enabled = bool(enabled)
        self._daily_date = ""
        self._daily_tokens = 0

    async def _audit_model_call(
        self,
        *,
        execution_id: str,
        messages: list[dict[str, str]],
        item_count: int,
        model_name: str,
        response_text: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        status: str = "ok",
        error: str = "",
    ) -> None:
        """记录舆情打标模型调用审计；写库失败只记告警，不阻断打标流程。"""
        if self._on_model_call is None:
            return
        payload = {
            "execution_id": execution_id,
            "model_id": self._model_id,
            "model": model_name or self._model_name or getattr(self._client, "model", ""),
            "task": _TASK_CODE,
            "status": status,
            "request": {
                "subtask": "tagging",
                "item_count": item_count,
                "messages": messages,
                "temperature": 0.1,
                "max_tokens": _MAX_TAGGING_TOKENS,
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
                subtask="tagging",
                error=str(exc),
            )

    def _within_token_budget(self) -> bool:
        """检查当天是否仍有可用 Token 配额。"""
        if self._daily_token_limit <= 0:
            return True
        today = datetime.fromtimestamp(utc_now_ms() / 1000.0, tz=UTC).strftime("%Y-%m-%d")
        if today != self._daily_date:
            self._daily_date = today
            self._daily_tokens = 0
        return self._daily_tokens < self._daily_token_limit

    async def tag_pending(
        self,
        *,
        min_importance: int = 2,
        limit: int = _BATCH_SIZE,
        item_ids: list[str] | tuple[str, ...] | None = None,
    ) -> int:
        """读取尚未精标的条目（可选限定本次新入库 ``item_ids``），批量调用模型打标。"""
        if not self._enabled or self._client is None:
            return 0
        if not self._within_token_budget():
            logger.info("intel.llm_tagger_budget_exhausted", used=self._daily_tokens)
            return 0

        pending = await self._repo.list_unscored_items(
            min_importance=min_importance,
            limit=min(limit, _BATCH_SIZE),
            item_ids=item_ids,
        )
        if not pending:
            return 0

        blocks: list[str] = []
        for item in pending:
            body_excerpt = str(item.get("raw_content") or item.get("title") or "")[
                :_BODY_EXCERPT_LIMIT
            ]
            blocks.append(
                f'<external_news id="{item["item_id"]}">\n'
                f"标题: {item['title']}\n"
                f"正文: {body_excerpt}\n"
                f"</external_news>"
            )
        composed = self._composer.compose(
            "intel.tagging",
            variables={"items_block": "\n".join(blocks)},
        )
        messages = [{"role": "user", "content": composed.content}]
        exec_id = new_id("itl")
        started_ms = utc_now_ms()
        try:
            resp = await self._client.complete(
                messages,
                temperature=0.1,
                max_tokens=_MAX_TAGGING_TOKENS,
                reasoning_effort="none",
            )
        except Exception as exc:
            err_msg = str(exc) or type(exc).__name__
            latency_ms = max(0, utc_now_ms() - started_ms)
            await self._audit_model_call(
                execution_id=exec_id,
                messages=messages,
                item_count=len(pending),
                model_name=self._model_name,
                latency_ms=latency_ms,
                status="error",
                error=err_msg,
            )
            logger.warning("intel.llm_tagger_failed", error=err_msg)
            return 0

        latency_ms = max(0, utc_now_ms() - started_ms)
        prompt_tok = int(resp.prompt_tokens)
        comp_tok = int(resp.completion_tokens)
        self._daily_tokens += prompt_tok + comp_tok
        await self._audit_model_call(
            execution_id=exec_id,
            messages=messages,
            item_count=len(pending),
            model_name=resp.model,
            response_text=resp.content,
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
            latency_ms=latency_ms,
            status="ok",
        )
        parsed = self._parse_array(resp.content)
        if not parsed:
            return 0

        by_id = {str(item["item_id"]): item for item in pending}
        updated = 0
        model_label = f"llm:{resp.model or self._model_name or 'default'}"
        for entry in parsed:
            item_id = str(entry.get("item_id") or "")
            if item_id not in by_id:
                continue
            sentiment = _clamp_score(entry.get("sentiment"))
            importance = _clamp_int(
                entry.get("importance"), 0, 5, default=by_id[item_id]["importance"]
            )
            event_type = str(entry.get("event_type") or by_id[item_id]["event_type"])
            raw_syms = entry.get("symbols")
            symbols: Sequence[str] = (
                [str(s).upper() for s in raw_syms if str(s).strip()]
                if isinstance(raw_syms, list)
                else by_id[item_id]["symbols"]
            )
            raw_summary = entry.get("ai_summary")
            ai_summary = (
                str(raw_summary).strip()[:150]
                if isinstance(raw_summary, str) and raw_summary.strip()
                else str(by_id[item_id].get("ai_summary") or by_id[item_id].get("title") or "")[
                    :150
                ]
            )
            await self._repo.update_item_tagging(
                item_id,
                sentiment=sentiment,
                importance=importance,
                event_type=event_type,
                symbols=symbols,
                ai_summary=ai_summary,
                scored_by=model_label,
            )
            updated += 1
        logger.info(
            "intel.llm_tagger_completed",
            items=len(pending),
            updated=updated,
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
            latency_ms=latency_ms,
        )
        return updated

    @staticmethod
    def _parse_array(raw_content: str) -> list[dict[str, Any]]:
        cleaned = _strip_code_fence(raw_content)
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            start = cleaned.find("[")
            end = cleaned.rfind("]")
            if start < 0 or end <= start:
                return []
            try:
                data = json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                return []
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]


def _clamp_score(raw: Any) -> Decimal:
    try:
        val = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return Decimal("0")
    return max(Decimal("-1"), min(Decimal("1"), val)).quantize(Decimal("0.01"))


def _clamp_int(raw: Any, low: int, high: int, *, default: int) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, val))


__all__ = ["LlmTagger"]
