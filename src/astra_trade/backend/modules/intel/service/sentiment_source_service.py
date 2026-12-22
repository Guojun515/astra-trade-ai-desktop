"""舆情数据源配置服务：供网关路由读写数据源配置（API Key 仅输出脱敏掩码）。"""

from __future__ import annotations

from typing import Any

from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.infra.security import SecretBox
from astra_trade.backend.modules.intel.repository import SentimentSourceRepository
from astra_trade.common.domain.sentiment import SentimentSourceConfig


def _source_repository() -> SentimentSourceRepository:
    """构建绑定主库与密钥盒的数据源配置仓储。"""
    return SentimentSourceRepository(get_sessionmaker(), secret_box=SecretBox.from_settings())


def _source_payload(item: SentimentSourceConfig) -> dict[str, Any]:
    """序列化数据源配置（不含明文 API Key）。"""
    return {
        "source_id": item.source_id,
        "provider": item.provider,
        "kind": item.kind,
        "enabled": item.enabled,
        "interval_seconds": item.interval_seconds,
        "api_key_hint": item.api_key_hint,
        "options": item.options,
        "monthly_budget": item.monthly_budget,
        "daily_budget": item.daily_budget,
        "retention_raw_days": item.retention_raw_days,
        "retention_summary_days": item.retention_summary_days,
    }


async def list_sentiment_sources() -> list[dict[str, Any]]:
    """列出舆情数据源配置（API Key 仅返回脱敏掩码）。"""
    repository = _source_repository()
    await repository.ensure_defaults()
    items = await repository.list_sources(decrypt=False)
    return [_source_payload(item) for item in items]


async def save_sentiment_source(source_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """更新舆情数据源配置并返回脱敏后的配置。"""
    repository = _source_repository()
    updated = await repository.upsert_source(
        source_id,
        provider=str(body.get("provider") or "rss"),
        kind=str(body.get("kind") or "news"),
        enabled=bool(body.get("enabled", True)),
        interval_seconds=int(body.get("interval_seconds", 120)),
        api_key=body.get("api_key") if "api_key" in body else None,
        options=body.get("options") if isinstance(body.get("options"), dict) else None,
        monthly_budget=int(body.get("monthly_budget", 0)),
        daily_budget=int(body.get("daily_budget", 0)),
        retention_raw_days=int(body.get("retention_raw_days", 3)),
        retention_summary_days=int(body.get("retention_summary_days", 30)),
    )
    return _source_payload(updated)


__all__ = ["list_sentiment_sources", "save_sentiment_source"]
