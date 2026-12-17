"""Admin dashboard: a separate app (own port) for reviewing logged conversations.

Every route, including static assets, requires HTTP Basic auth (ADMIN_USER / ADMIN_PASSWORD).
"""

from __future__ import annotations

import base64
import csv
import io
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.storage import ChatStore, Filters

ADMIN_DIR = Path(__file__).resolve().parent.parent / "admin_static"

settings = get_settings()
store = ChatStore(settings.db_path)

app = FastAPI(title="Erasmus+ Assistant - Admin", docs_url=None, redoc_url=None, openapi_url=None)


def _authorized(header: str | None) -> bool:
    if not settings.admin_password or not header or not header.startswith("Basic "):
        return False
    try:
        user, _, password = base64.b64decode(header[6:]).decode().partition(":")
    except ValueError:
        return False
    return secrets.compare_digest(user.encode(), settings.admin_user.encode()) & secrets.compare_digest(
        password.encode(), settings.admin_password.encode()
    )


@app.middleware("http")
async def require_basic_auth(request: Request, call_next):
    if not settings.admin_password:
        return JSONResponse({"detail": "ADMIN_PASSWORD is not configured."}, status_code=503)
    if not _authorized(request.headers.get("authorization")):
        return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Erasmus+ admin"'})
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


app.mount("/assets", StaticFiles(directory=ADMIN_DIR), name="assets")
app.mount("/shared", StaticFiles(directory=ADMIN_DIR.parent / "static"), name="shared")  # logo, markdown.js


DATE = r"^(\d{4}-\d{2}-\d{2})?$"
EXPORT_COLUMNS = [
    "id",
    "created_at",
    "conversation_id",
    "lang",
    "status",
    "rating",
    "model",
    "tier",
    "cost_usd",
    "latency_ms",
    "question",
    "answer",
]


def _filters(
    date_from: Annotated[str, Query(pattern=DATE)] = "",
    date_to: Annotated[str, Query(pattern=DATE)] = "",
    lang: str = "",
    status: str = "",
    rating: str = "",
    q: Annotated[str, Query(max_length=200)] = "",
) -> Filters:
    return Filters(date_from=date_from, date_to=date_to, lang=lang, status=status, rating=rating, search=q.strip())


FiltersDep = Annotated[Filters, Depends(_filters)]


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(ADMIN_DIR / "index.html")


@app.get("/api/stats")
def stats(filters: FiltersDep) -> dict:
    return store.stats(filters)


@app.get("/api/messages")
def messages(
    filters: FiltersDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    return store.list_messages(filters, limit, offset)


@app.get("/api/conversations/{conversation_id}")
def conversation(conversation_id: str) -> list[dict]:
    return store.conversation(conversation_id)


@app.get("/api/export.csv")
def export_csv(filters: FiltersDep) -> StreamingResponse:
    def lines() -> Iterator[str]:
        yield "\ufeff"  # BOM so Excel opens Arabic text correctly
        for row in [EXPORT_COLUMNS, *([r[c] for c in EXPORT_COLUMNS] for r in store.export_rows(filters))]:
            buffer = io.StringIO()
            csv.writer(buffer).writerow(row)
            yield buffer.getvalue()

    return StreamingResponse(
        lines(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=erasmus-conversations.csv"},
    )
