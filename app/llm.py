"""Minimal streaming client for any OpenAI-compatible chat completions API."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

import httpx

from app.config import Settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Raised when the upstream model provider fails."""


async def stream_chat(settings: Settings, messages: list[dict[str, str]]) -> AsyncIterator[str]:
    """Yield text chunks of the assistant reply."""
    payload: dict = {
        "model": settings.llm_models[0],
        "messages": messages,
        "max_tokens": settings.llm_max_tokens,
        "temperature": 0.3,
        "stream": True,
    }
    if len(settings.llm_models) > 1:
        payload["models"] = settings.llm_models  # OpenRouter fallback routing

    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "HTTP-Referer": settings.site_url,
        "X-Title": "Erasmus+ Assistant - National Erasmus+ Office Palestine",
    }
    url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"

    async with (
        httpx.AsyncClient(timeout=settings.llm_timeout_s) as client,
        client.stream("POST", url, json=payload, headers=headers) as resp,
    ):
        if resp.status_code != 200:
            body = (await resp.aread())[:300]
            log.warning("LLM HTTP %s: %s", resp.status_code, body)
            raise LLMError(f"upstream status {resp.status_code}")
        async for line in resp.aiter_lines():
            chunk = _parse_sse_line(line)
            if chunk:
                yield chunk


def _parse_sse_line(line: str) -> str:
    """Extract the content delta from one SSE line ("" when there is none)."""
    if not line.startswith("data:"):
        return ""
    data = line[5:].strip()
    if not data or data == "[DONE]":
        return ""
    try:
        event = json.loads(data)
    except json.JSONDecodeError:
        return ""
    if "error" in event:
        raise LLMError(str(event["error"])[:300])
    choices = event.get("choices") or [{}]
    return (choices[0].get("delta") or {}).get("content") or ""
