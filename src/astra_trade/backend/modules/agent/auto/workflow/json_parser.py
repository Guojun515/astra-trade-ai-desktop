"""模型 JSON 输出解析器。"""

from __future__ import annotations

import json
import re
from typing import Any

from astra_trade.backend.modules.agent.auto.workflow.error import WorkflowError

_DSML_INVOKE_RE = re.compile(
    r"<[｜|]+DSML[｜|]+\s*invoke\s+name=\"([^\"]+)\"[^>]*>(.*?)</[｜|]+DSML[｜|]+\s*invoke>",
    re.DOTALL,
)
_DSML_PARAM_RE = re.compile(
    r"<[｜|]+DSML[｜|]+\s*parameter\s+name=\"([^\"]+)\"[^>]*>(.*?)</[｜|]+DSML[｜|]+\s*parameter>",
    re.DOTALL,
)


def _parse_dsml_invokes(content: str) -> list[dict[str, Any]]:
    """把 DeepSeek DSML 格式的工具调用标签解析为标准 ``{"tool", "arguments"}`` 对象。"""
    invokes: list[dict[str, Any]] = []
    for tool_name, body in _DSML_INVOKE_RE.findall(content):
        params: dict[str, Any] = {}
        for param_name, raw_val in _DSML_PARAM_RE.findall(body):
            val_text = raw_val.strip()
            try:
                parsed: Any = json.loads(val_text)
            except json.JSONDecodeError:
                parsed = val_text
            params[param_name] = parsed
        if set(params.keys()) == {"arguments"} and isinstance(params["arguments"], dict):
            arguments: dict[str, Any] = params["arguments"]
        else:
            arguments = params
        invokes.append({"tool": tool_name.strip(), "arguments": arguments})
    return invokes


def parse_json_object(content: str) -> dict[str, Any]:
    """从模型输出中提取第一个 JSON 对象。"""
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
    """按顺序提取模型输出中的所有 JSON 对象（兼容 DeepSeek DSML 工具调用）。"""
    dsml_invokes = _parse_dsml_invokes(content)
    if dsml_invokes:
        return dsml_invokes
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
