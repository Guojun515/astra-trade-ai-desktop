"""舆情数据源配置仓储（API Key 以 Fernet 密文存储）。"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.infra.security import SecretBox, redact_secret
from astra_trade.backend.modules.intel.models.entity import SentimentSource
from astra_trade.common.domain.sentiment import SentimentSourceConfig
from astra_trade.common.utils.time import utc_now_ms

DEFAULT_FREE_SOURCES: tuple[dict[str, Any], ...] = (
    {
        "source_id": "alternative_fng",
        "provider": "alternative_fng",
        "kind": "metric",
        "enabled": True,
        "interval_seconds": 3600,
        "options": {"limit": 30},
    },
    {
        "source_id": "cmc_fng",
        "provider": "cmc_fng",
        "kind": "metric",
        "enabled": False,
        "interval_seconds": 3600,
        "options": {},
    },
    {
        "source_id": "odaily_rss",
        "provider": "rss",
        "kind": "news",
        "enabled": True,
        "interval_seconds": 90,
        "options": {
            "lang": "zh",
            "feeds": ["https://rss.odaily.news/rss/newsflash"],
            "weight": 1.0,
        },
    },
    {
        "source_id": "blockbeats_rss",
        "provider": "rss",
        "kind": "news",
        "enabled": True,
        "interval_seconds": 90,
        "options": {
            "lang": "zh",
            "feeds": ["https://api.theblockbeats.news/v2/rss/newsflash"],
            "weight": 1.0,
        },
    },
    {
        "source_id": "english_rss",
        "provider": "rss",
        "kind": "news",
        "enabled": True,
        "interval_seconds": 240,
        "options": {
            "lang": "en",
            "feeds": [
                "https://www.coindesk.com/arc/outboundfeeds/rss/",
                "https://cointelegraph.com/rss",
            ],
            "weight": 1.0,
        },
    },
    {
        "source_id": "tavily_search",
        "provider": "tavily",
        "kind": "search",
        "enabled": False,
        "interval_seconds": 0,
        "monthly_budget": 1000,
        "daily_budget": 40,
        "options": {"cache_ttl_seconds": 900},
    },
    {
        "source_id": "exa_search",
        "provider": "exa",
        "kind": "search",
        "enabled": False,
        "interval_seconds": 0,
        "monthly_budget": 2000,
        "daily_budget": 80,
        "options": {"cache_ttl_seconds": 900},
    },
)


class SentimentSourceRepository(BaseRepository[SentimentSource]):
    """管理 ``sentiment_source`` 表的读写与默认免费源初始化。"""

    model = SentimentSource

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        secret_box: SecretBox | None = None,
    ) -> None:
        """绑定会话工厂与密钥加密盒。"""
        super().__init__(session_factory)
        self._session_factory = session_factory
        self._secret_box = secret_box

    async def ensure_defaults(self) -> int:
        """若默认免费源不存在则初始化，不覆盖用户已有修改。"""
        created = 0
        now = utc_now_ms()
        async with self._session_factory() as session:
            existing = set(await session.scalars(select(SentimentSource.source_id)))
            for item in DEFAULT_FREE_SOURCES:
                if item["source_id"] in existing:
                    continue
                session.add(
                    SentimentSource(
                        source_id=item["source_id"],
                        provider=item["provider"],
                        kind=item["kind"],
                        enabled=bool(item.get("enabled", True)),
                        interval_seconds=int(item.get("interval_seconds", 120)),
                        options_json=json.dumps(item.get("options", {}), ensure_ascii=False),
                        monthly_budget=int(item.get("monthly_budget", 0)),
                        daily_budget=int(item.get("daily_budget", 0)),
                        updated_at_ms=now,
                    )
                )
                created += 1
            if created:
                await session.commit()
        return created

    async def list_sources(self, *, decrypt: bool = False) -> list[SentimentSourceConfig]:
        """列出全部数据源配置。"""
        async with self._session_factory() as session:
            rows = list(
                await session.scalars(
                    select(SentimentSource).order_by(
                        SentimentSource.kind, SentimentSource.source_id
                    )
                )
            )
            return [self._to_config(row, decrypt=decrypt) for row in rows]

    async def upsert_source(
        self,
        source_id: str,
        *,
        provider: str,
        kind: str,
        enabled: bool = True,
        interval_seconds: int = 120,
        api_key: str | None = None,
        options: dict[str, Any] | None = None,
        monthly_budget: int = 0,
        daily_budget: int = 0,
        retention_raw_days: int = 3,
        retention_summary_days: int = 30,
    ) -> SentimentSourceConfig:
        """新增或更新数据源配置；传入非空 ``api_key`` 时加密更新，传 None 保留原值。"""
        now = utc_now_ms()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(SentimentSource).where(SentimentSource.source_id == source_id)
            )
            if row is None:
                row = SentimentSource(
                    source_id=source_id,
                    provider=provider,
                    kind=kind,
                )
                session.add(row)
            row.provider = provider
            row.kind = kind
            row.enabled = enabled
            row.interval_seconds = interval_seconds
            if options is not None:
                row.options_json = json.dumps(options, ensure_ascii=False)
            row.monthly_budget = monthly_budget
            row.daily_budget = daily_budget
            row.retention_raw_days = max(1, retention_raw_days)
            row.retention_summary_days = max(1, retention_summary_days)
            row.updated_at_ms = now
            if api_key is not None:
                if api_key.strip():
                    if self._secret_box is None:
                        raise RuntimeError("保存加密 API Key 需要 SecretBox")
                    row.api_key_enc = self._secret_box.encrypt(api_key.strip())
                    row.api_key_hint = redact_secret(api_key.strip())
                else:
                    row.api_key_enc = ""
                    row.api_key_hint = ""
            await session.commit()
            return self._to_config(row, decrypt=False)

    def _to_config(self, row: SentimentSource, *, decrypt: bool) -> SentimentSourceConfig:
        """ORM 行转为领域配置 DTO。"""
        api_key = ""
        if decrypt and row.api_key_enc and self._secret_box is not None:
            api_key = self._secret_box.decrypt(row.api_key_enc)
        try:
            options = json.loads(row.options_json or "{}")
        except json.JSONDecodeError:
            options = {}
        return SentimentSourceConfig(
            source_id=row.source_id,
            provider=row.provider,
            kind=row.kind,
            enabled=row.enabled,
            interval_seconds=row.interval_seconds,
            api_key=api_key,
            api_key_hint=row.api_key_hint,
            options=options if isinstance(options, dict) else {},
            monthly_budget=row.monthly_budget,
            daily_budget=row.daily_budget,
            retention_raw_days=row.retention_raw_days,
            retention_summary_days=row.retention_summary_days,
        )


__all__ = ["DEFAULT_FREE_SOURCES", "SentimentSourceRepository"]
