"""FastAPI application: serves the website and the streaming chat endpoint."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import llm
from app.config import get_settings
from app.guard import RateLimiter, clean_text, detect_language, has_meaningful_text, normalize_question, trim_history
from app.prompts import REFUSAL_AR, REFUSAL_EN, is_refusal, system_prompt
from app.storage import ChatStore, hash_client

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
UUID_PATTERN = r"^[0-9a-fA-F-]{8,64}$"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("erasmus")

settings = get_settings()
limiter = RateLimiter(settings.rate_limit_per_minute)
store = ChatStore(settings.db_path)

app = FastAPI(
    title="Erasmus+ Assistant - National Erasmus+ Office Palestine", docs_url=None, redoc_url=None, openapi_url=None
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=40)
    conversation_id: str = Field(default="unknown", pattern=UUID_PATTERN + "|^unknown$")


class FeedbackRequest(BaseModel):
    message_id: int
    conversation_id: str = Field(pattern=UUID_PATTERN)
    rating: Literal[1, -1]


ERRORS = {
    "en": {
        "busy": "The assistant is busy right now. Please try again in a minute.",
        "too_long": "Your question is too long. Please keep it under {limit} characters.",
        "cut_off": "\n\n_(The answer was cut off because it is long. Ask about one part, e.g. one deadline.)_",
        "rate": "You're sending messages too quickly. Please wait a moment.",
        "daily": "You've reached the fair-use limit of questions for today. Please come back tomorrow, "
        "or email erasmus.palestine@gmail.com.",
        "quota": "The assistant has reached its daily limit and will be back after 02:00 (Palestine time). "
        "Meanwhile you can email erasmus.palestine@gmail.com.",
    },
    "ar": {
        "busy": "المساعد مشغول حاليًا. يرجى المحاولة مرة أخرى بعد دقيقة.",
        "too_long": "سؤالك طويل جدًا. يرجى ألا يتجاوز {limit} حرف.",
        "cut_off": "\n\n_(انقطعت الإجابة لأنها طويلة. اسأل عن جزء واحد، مثل نشاط أو موعد نهائي واحد.)_",
        "rate": "أنت ترسل الرسائل بسرعة كبيرة. يرجى الانتظار قليلًا.",
        "daily": "لقد وصلت إلى الحد اليومي للاستخدام العادل. يرجى العودة غدًا أو مراسلة erasmus.palestine@gmail.com.",
        "quota": "وصل المساعد إلى حده اليومي وسيعود بعد الساعة 02:00 بتوقيت فلسطين. "
        "يمكنك في الأثناء مراسلة erasmus.palestine@gmail.com.",
    },
}
REFUSALS = {"en": REFUSAL_EN, "ar": REFUSAL_AR}


async def replay(text: str) -> AsyncIterator[str]:
    """Stream a ready-made answer (cache or local refusal) the same way as a model reply."""
    yield text


def client_ip(request: Request) -> str:
    # Behind Tailscale, uvicorn's --proxy-headers already resolves X-Forwarded-For.
    return request.client.host if request.client else "unknown"


def sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request) -> StreamingResponse:
    limit = settings.max_message_chars
    for m in body.messages:
        if m.role == "user" and len(m.content.strip()) > limit:
            lang = detect_language(m.content)
            raise HTTPException(status_code=413, detail=ERRORS[lang]["too_long"].format(limit=limit))
    history = [
        {"role": m.role, "content": clean_text(m.content, settings.max_context_answer_chars)} for m in body.messages
    ]
    history = trim_history(history, settings.max_history_turns)
    if not history or history[-1]["role"] != "user":
        raise HTTPException(status_code=422, detail="Last message must be from the user.")

    question = history[-1]["content"]
    lang = detect_language(question)
    ip = client_ip(request)
    if not limiter.allow(ip):
        raise HTTPException(status_code=429, detail=ERRORS[lang]["rate"])

    is_first = sum(m["role"] == "user" for m in history) == 1
    client_hash = hash_client(ip, settings.ip_hash_salt)
    meta: dict = {}
    if not has_meaningful_text(question):
        source, meta["model"] = replay(REFUSALS[lang]), "local"
    elif is_first and (
        cached := await asyncio.to_thread(store.cached_answer, normalize_question(question), settings.answer_cache_days)
    ):
        source, meta["model"] = replay(cached), "cache"
    elif await asyncio.to_thread(store.model_calls_last_24h, client_hash) >= settings.fair_use_per_day:
        raise HTTPException(status_code=429, detail=ERRORS[lang]["daily"])
    else:
        source = llm.stream_chat(settings, [{"role": "system", "content": system_prompt()}, *history], meta)

    async def events() -> AsyncIterator[str]:
        started = time.monotonic()
        parts: list[str] = []
        status = "answered"
        try:
            async for chunk in source:
                parts.append(chunk)
                yield sse("token", chunk)
        except llm.QuotaExceeded:
            log.warning("provider daily quota used up")
            status = "error"
            yield sse("error", ERRORS[lang]["quota"])
        except Exception:  # noqa: BLE001 - never leak provider errors to the browser
            log.exception("chat failed")
            status = "error"
            yield sse("error", ERRORS[lang]["busy"])
        if status == "answered" and meta.get("finish_reason") == "length":
            status = "incomplete"  # never served from the cache
            notice = ERRORS[lang]["cut_off"]
            parts.append(notice)
            yield sse("token", notice)
        answer = "".join(parts)
        if status == "answered" and is_refusal(answer):
            status = "refused"
        try:
            message_id = await asyncio.to_thread(
                store.log_exchange,
                conversation_id=body.conversation_id,
                lang=lang,
                question=question,
                answer=answer,
                status=status,
                model=meta.get("model"),
                latency_ms=int((time.monotonic() - started) * 1000),
                client_hash=client_hash,
                is_first=is_first,
                tier=meta.get("tier"),
                cost_usd=meta.get("cost"),
            )
            yield sse("meta", {"message_id": message_id})
        except Exception:  # noqa: BLE001 - logging must never break the chat
            log.exception("could not store exchange")
        yield sse("done", "")

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/feedback", status_code=204)
async def feedback(body: FeedbackRequest) -> None:
    if not await asyncio.to_thread(store.set_rating, body.message_id, body.conversation_id, body.rating):
        raise HTTPException(status_code=404, detail="Message not found.")
