"""SQLite conversation log: one row per question/answer exchange."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT    NOT NULL,
    created_at      TEXT    NOT NULL,          -- UTC ISO-8601
    lang            TEXT    NOT NULL,          -- "ar" | "en"
    question        TEXT    NOT NULL,
    answer          TEXT    NOT NULL DEFAULT '',
    status          TEXT    NOT NULL,          -- "answered" | "refused" | "error"
    model           TEXT,
    latency_ms      INTEGER,
    client_hash     TEXT,
    rating          INTEGER                    -- 1 helpful, -1 not helpful, NULL none
);
CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);
"""

STATUSES = ("answered", "refused", "error")


@dataclass(frozen=True)
class Filters:
    """Dashboard filters; empty values mean "any"."""

    date_from: str = ""  # YYYY-MM-DD (UTC)
    date_to: str = ""
    lang: str = ""
    status: str = ""
    rating: str = ""  # "up" | "down" | "none"
    search: str = ""

    def where(self) -> tuple[str, list[Any]]:
        clauses, params = [], []
        if self.date_from:
            clauses.append("created_at >= ?")
            params.append(self.date_from)
        if self.date_to:
            clauses.append("created_at < date(?, '+1 day')")
            params.append(self.date_to)
        if self.lang in ("ar", "en"):
            clauses.append("lang = ?")
            params.append(self.lang)
        if self.status in STATUSES:
            clauses.append("status = ?")
            params.append(self.status)
        if self.rating == "up":
            clauses.append("rating = 1")
        elif self.rating == "down":
            clauses.append("rating = -1")
        elif self.rating == "none":
            clauses.append("rating IS NULL")
        if self.search:
            clauses.append("(question LIKE ? OR answer LIKE ?)")
            params += [f"%{self.search}%"] * 2
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def hash_client(ip: str, salt: str) -> str:
    """Pseudonymous visitor id: lets us count unique visitors without storing IPs."""
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()[:16]


class ChatStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        try:
            yield db
            db.commit()
        finally:
            db.close()

    # ---- writes (chat site) -------------------------------------------------
    def log_exchange(
        self,
        *,
        conversation_id: str,
        lang: str,
        question: str,
        answer: str,
        status: str,
        model: str | None,
        latency_ms: int,
        client_hash: str,
    ) -> int:
        with self._connect() as db:
            cur = db.execute(
                "INSERT INTO messages (conversation_id, created_at, lang, question, answer, status, model,"
                " latency_ms, client_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                    lang,
                    question,
                    answer,
                    status,
                    model,
                    latency_ms,
                    client_hash,
                ),
            )
            return int(cur.lastrowid)

    def set_rating(self, message_id: int, conversation_id: str, rating: int) -> bool:
        """Rate a message; the conversation id must match, so visitors can only rate their own answers."""
        with self._connect() as db:
            cur = db.execute(
                "UPDATE messages SET rating = ? WHERE id = ? AND conversation_id = ?",
                (rating, message_id, conversation_id),
            )
            return cur.rowcount == 1

    # ---- reads (dashboard) --------------------------------------------------
    def stats(self, filters: Filters) -> dict[str, Any]:
        where, params = filters.where()
        with self._connect() as db:
            row = db.execute(
                f"""SELECT COUNT(*) AS questions,
                           COUNT(DISTINCT conversation_id) AS conversations,
                           COUNT(DISTINCT client_hash) AS visitors,
                           SUM(status = 'answered') AS answered,
                           SUM(status = 'refused') AS refused,
                           SUM(status = 'error') AS errors,
                           SUM(lang = 'ar') AS arabic,
                           SUM(lang = 'en') AS english,
                           SUM(rating = 1) AS helpful,
                           SUM(rating = -1) AS not_helpful,
                           CAST(AVG(CASE WHEN status != 'error' THEN latency_ms END) AS INTEGER) AS avg_latency_ms
                    FROM messages{where}""",
                params,
            ).fetchone()
            daily = db.execute(
                f"""SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS questions,
                           SUM(status = 'refused') AS refused, SUM(status = 'error') AS errors
                    FROM messages{where} GROUP BY day ORDER BY day DESC LIMIT 60""",
                params,
            ).fetchall()
            models = db.execute(
                f"""SELECT COALESCE(model, '-') AS model, COUNT(*) AS n FROM messages{where}
                    GROUP BY model ORDER BY n DESC""",
                params,
            ).fetchall()
        return {
            "totals": {key: (value or 0) for key, value in dict(row).items()},
            "daily": [dict(r) for r in reversed(daily)],
            "models": [dict(r) for r in models],
        }

    def list_messages(self, filters: Filters, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        where, params = filters.where()
        with self._connect() as db:
            total = db.execute(f"SELECT COUNT(*) FROM messages{where}", params).fetchone()[0]
            rows = db.execute(
                f"""SELECT id, conversation_id, created_at, lang, question, answer, status, model,
                           latency_ms, rating
                    FROM messages{where} ORDER BY id DESC LIMIT ? OFFSET ?""",
                [*params, limit, offset],
            ).fetchall()
        return {"total": total, "items": [dict(r) for r in rows]}

    def conversation(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT id, created_at, lang, question, answer, status, model, latency_ms, rating
                   FROM messages WHERE conversation_id = ? ORDER BY id""",
                (conversation_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def export_rows(self, filters: Filters):
        where, params = filters.where()
        with self._connect() as db:
            yield from db.execute(
                f"""SELECT id, created_at, conversation_id, lang, status, rating, model, latency_ms,
                           question, answer FROM messages{where} ORDER BY id""",
                params,
            ).fetchall()
