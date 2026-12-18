"""Minimal streaming client for any OpenAI-compatible chat completions API.

Models are tried in tiers: the free models first, then - if they are unavailable (daily quota used up,
upstream rate limit, provider error) before any text was produced - the paid fallback models.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

import httpx

from app.config import Settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Raised when the upstream model provider fails."""


class QuotaExceeded(LLMError):
    """The provider refused the request because a (daily) usage limit is used up."""


async def stream_chat(
    settings: Settings, messages: list[dict[str, str]], meta: dict | None = None
) -> AsyncIterator[str]:
    """Yield text chunks of the assistant reply.

    ``meta`` is filled with ``model`` (the model that answered), ``tier`` ("free"/"paid"),
    ``finish_reason`` ("length" = cut off by the token limit) and, when reported, ``cost`` in USD.
    """
    meta = {} if meta is None else meta
    tiers = [("free", settings.llm_models), ("paid", settings.llm_paid_models)]
    tiers = [(name, models) for name, models in tiers if models]

    async with httpx.AsyncClient(timeout=settings.llm_timeout_s) as client:
        for index, (tier, models) in enumerate(tiers):
            has_fallback = index < len(tiers) - 1
            produced = False
            try:
                async for chunk in _stream_models(client, settings, models, messages, meta):
                    produced = True
                    yield chunk
                meta["tier"] = tier
                return
            except LLMError as exc:
                if produced or not has_fallback:
                    raise
                log.warning("%s models unavailable (%s); falling back to paid models", tier, exc)


async def _stream_models(
    client: httpx.AsyncClient, settings: Settings, models: list[str], messages: list[dict[str, str]], meta: dict
) -> AsyncIterator[str]:
    payload: dict = {
        "model": models[0],
        "messages": messages,
        "max_tokens": settings.llm_max_tokens,
        "temperature": 0.3,
        "stream": True,
        "usage": {"include": True},  # OpenRouter: report the cost in the final chunk
    }
    if len(models) > 1:
        payload["models"] = models  # OpenRouter fallback routing within the tier
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "HTTP-Referer": settings.site_url,
        "X-Title": "Erasmus+ Assistant - National Erasmus+ Office Palestine",
    }
    url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"

    async with client.stream("POST", url, json=payload, headers=headers) as resp:
        if resp.status_code != 200:
            body = (await resp.aread())[:300]
            log.warning("LLM HTTP %s: %s", resp.status_code, body)
            if resp.status_code == 429 and b"per-day" in body:
                raise QuotaExceeded("daily provider quota used up")
            raise LLMError(f"upstream status {resp.status_code}")
        async for line in resp.aiter_lines():
            chunk, event = _parse_sse_line(line)
            if event:
                if event.get("model"):
                    meta["model"] = event["model"]
                finish = (event.get("choices") or [{}])[0].get("finish_reason")
                if finish:
                    meta["finish_reason"] = finish
                cost = (event.get("usage") or {}).get("cost")
                if cost is not None:
                    meta["cost"] = float(cost)
            if chunk:
                yield chunk


def _parse_sse_line(line: str) -> tuple[str, dict | None]:
    """Return (content delta, parsed event) from one SSE line; ("", None) when there is nothing."""
    if not line.startswith("data:"):
        return "", None
    data = line[5:].strip()
    if not data or data == "[DONE]":
        return "", None
    try:
        event = json.loads(data)
    except json.JSONDecodeError:
        return "", None
    if "error" in event:
        raise LLMError(str(event["error"])[:300])
    choices = event.get("choices") or [{}]
    return (choices[0].get("delta") or {}).get("content") or "", event
