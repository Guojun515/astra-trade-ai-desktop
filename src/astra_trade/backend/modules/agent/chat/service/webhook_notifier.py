"""轻量 Webhook 通知器：支持 Telegram Bot API 与飞书机器人 Webhook。"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

import httpx
import structlog

logger = structlog.get_logger(__name__)


async def send_report_webhook(
    event: Mapping[str, Any],
    *,
    timeout_seconds: float = 10.0,
) -> dict[str, bool]:
    """按环境变量开关向 Telegram / 飞书推送报告完成摘要。"""
    channels = {str(ch).strip().lower() for ch in (event.get("channels") or [])}
    name = str(event.get("name") or event.get("task_id") or "定时报告")
    run_id = str(event.get("run_id") or "")
    summary = str(event.get("summary_md") or "").strip()[:800]
    text = f"【AstraTrade 报告】{name}\n运行ID: {run_id}" + (f"\n\n{summary}" if summary else "")
    results: dict[str, bool] = {}

    tg_token = os.getenv("ASTRA_TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("ASTRA_TELEGRAM_CHAT_ID", "").strip()
    if "telegram" in channels and tg_token and tg_chat:
        url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(url, json={"chat_id": tg_chat, "text": text})
                results["telegram"] = resp.is_success
        except Exception as exc:
            logger.warning("report.webhook_telegram_failed", error=str(exc))
            results["telegram"] = False

    feishu_url = os.getenv("ASTRA_FEISHU_WEBHOOK_URL", "").strip()
    if "feishu" in channels and feishu_url:
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(
                    feishu_url,
                    json={"msg_type": "text", "content": {"text": text}},
                )
                results["feishu"] = resp.is_success
        except Exception as exc:
            logger.warning("report.webhook_feishu_failed", error=str(exc))
            results["feishu"] = False

    return results


__all__ = ["send_report_webhook"]
