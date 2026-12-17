"""FastAPI application: serves the website and the streaming chat endpoint."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import llm
from app.config import get_settings
from app.guard import RateLimiter, clean_text, detect_language, trim_history
from app.prompts import system_prompt

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("erasmus")

settings = get_settings()
limiter = RateLimiter(settings.rate_limit_per_minute)

app = FastAPI(
    title="Erasmus+ Assistant - National Erasmus+ Office Palestine", docs_url=None, redoc_url=None, openapi_url=None
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=40)


ERRORS = {
    "en": {
        "busy": "The assistant is busy right now. Please try again in a minute.",
        "rate": "You're sending messages too quickly. Please wait a moment.",
    },
    "ar": {
        "busy": "المساعد مشغول حاليًا. يرجى المحاولة مرة أخرى بعد دقيقة.",
        "rate": "أنت ترسل الرسائل بسرعة كبيرة. يرجى الانتظار قليلًا.",
    },
}


def client_ip(request: Request) -> str:
    # Behind Tailscale, uvicorn's --proxy-headers already resolves X-Forwarded-For.
    return request.client.host if request.client else "unknown"


def sse(event: str, data: str) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request) -> StreamingResponse:
    history = [{"role": m.role, "content": clean_text(m.content, settings.max_message_chars)} for m in body.messages]
    history = trim_history(history, settings.max_history_turns)
    if not history or history[-1]["role"] != "user":
        raise HTTPException(status_code=422, detail="Last message must be from the user.")

    lang = detect_language(history[-1]["content"])
    if not limiter.allow(client_ip(request)):
        raise HTTPException(status_code=429, detail=ERRORS[lang]["rate"])

    messages = [{"role": "system", "content": system_prompt()}, *history]

    async def events() -> AsyncIterator[str]:
        try:
            async for chunk in llm.stream_chat(settings, messages):
                yield sse("token", chunk)
        except Exception:  # noqa: BLE001 - never leak provider errors to the browser
            log.exception("chat failed")
            yield sse("error", ERRORS[lang]["busy"])
        yield sse("done", "")

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
