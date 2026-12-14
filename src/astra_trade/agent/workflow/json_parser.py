"""Model JSON output parser."""

from __future__ import annotations

import json
from typing import Any

from astra_trade.agent.workflow.error import WorkflowError


def parse_json_object(content: str) -> dict[str, Any]:
    """Extract the first JSON object from model output."""
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start = text.find("{")
    if start < 0:
        raise WorkflowError("Model did not return a valid JSON object")
    try:
        payload, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        raise WorkflowError(f"Model JSON parsing failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise WorkflowError("Model did not return a JSON object")
    return payload


def parse_json_objects(content: str) -> list[dict[str, Any]]:
    """Extract all JSON objects from model output in order."""
    decoder = json.JSONDecoder()
    payloads: list[dict[str, Any]] = []
    text = content
    length = len(text)
    idx = 0
    while idx < length:
        start = text.find("{", idx)
        if start < 0:
            break
        try:
            payload, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            idx = start + 1
            continue
        if isinstance(payload, dict):
            payloads.append(payload)
        idx = max(end, start + 1)
    return payloads


__all__ = ["parse_json_object", "parse_json_objects"]
