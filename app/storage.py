"""SQLite conversation log: one row per question/answer exchange."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.guard import normalize_question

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
    rating          INTEGER,                   -- 1 helpful, -1 not helpful, NULL none
    question_key    TEXT,                      -- normalised question (answer cache)
    is_first        INTEGER NOT NULL DEFAULT 0, -- 1 = first question of its conversation
    tier            TEXT,                      -- "free" | "paid" | NULL (cache/local/error)
    cost_usd        REAL                       -- provider-reported cost of the answer
);
CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);
"""

# Columns added after the first release; created on start-up for existing databases.
MIGRATIONS = {
    "question_key": "ALTER TABLE messages ADD COLUMN question_key TEXT",
    "is_first": "ALTER TABLE messages ADD COLUMN is_first INTEGER NOT NULL DEFAULT 0",
    "tier": "ALTER TABLE messages ADD COLUMN tier TEXT",
    "cost_usd": "ALTER TABLE messages ADD COLUMN cost_usd REAL",
}
NO_MODEL_CALL = ("cache", "local")

STATUSES = ("answered", "incomplete", "refused", "error")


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
            self._migrate(db)

    @staticmethod
    def _migrate(db: sqlite3.Connection) -> None:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(messages)")}
        missing = [name for name in MIGRATIONS if name not in columns]
        for name in missing:
            db.execute(MIGRATIONS[name])
        if {"question_key", "is_first"} & set(missing):  # backfill rows logged before these columns existed
            for row in db.execute("SELECT id, question FROM messages").fetchall():
                db.execute(
                    "UPDATE messages SET question_key = ? WHERE id = ?",
                    (normalize_question(row["question"]), row["id"]),
                )
            db.execute(
                "UPDATE messages SET is_first = 1 WHERE id IN (SELECT MIN(id) FROM messages GROUP BY conversation_id)"
            )
        db.execute("CREATE INDEX IF NOT EXISTS idx_messages_cache ON messages(question_key, is_first, status)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_messages_client ON messages(client_hash, created_at)")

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
        is_first: bool = False,
        tier: str | None = None,
        cost_usd: float | None = None,
    ) -> int:
        with self._connect() as db:
            cur = db.execute(
                "INSERT INTO messages (conversation_id, created_at, lang, question, answer, status, model,"
                " latency_ms, client_hash, question_key, is_first, tier, cost_usd)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                    normalize_question(question),
                    int(is_first),
                    tier,
                    cost_usd,
                ),
            )
            return int(cur.lastrowid)

    def model_calls_last_24h(self, client_hash: str) -> int:
        """Questions this visitor sent to the model in the last 24 hours (fair-use counter)."""
        since = (datetime.now(UTC) - timedelta(days=1)).isoformat(timespec="seconds")
        with self._connect() as db:
            return db.execute(
                "SELECT COUNT(*) FROM messages WHERE client_hash = ? AND created_at >= ? AND status != 'error'"
                " AND COALESCE(model, '') NOT IN (?, ?)",
                (client_hash, since, *NO_MODEL_CALL),
            ).fetchone()[0]

    def cached_answer(self, question_key: str, max_age_days: int) -> str | None:
        """Latest good answer to the same first question (never one rated "not helpful")."""
        if max_age_days <= 0 or not question_key:
            return None
        since = (datetime.now(UTC) - timedelta(days=max_age_days)).isoformat(timespec="seconds")
        with self._connect() as db:
            row = db.execute(
                """SELECT answer FROM messages
                   WHERE question_key = ? AND is_first = 1 AND status = 'answered'
                     AND COALESCE(rating, 0) >= 0 AND created_at >= ? AND answer != ''
                   ORDER BY id DESC LIMIT 1""",
                (question_key, since),
            ).fetchone()
        return row["answer"] if row else None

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
                           SUM(status = 'incomplete') AS incomplete,
                           SUM(status = 'refused') AS refused,
                           SUM(status = 'error') AS errors,
                           SUM(lang = 'ar') AS arabic,
                           SUM(lang = 'en') AS english,
                           SUM(rating = 1) AS helpful,
                           SUM(rating = -1) AS not_helpful,
                           SUM(tier = 'paid') AS paid,
                           ROUND(COALESCE(SUM(cost_usd), 0), 4) AS cost_usd,
                           SUM(model IN ('cache', 'local')) AS saved,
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
                           latency_ms, rating, tier, cost_usd
                    FROM messages{where} ORDER BY id DESC LIMIT ? OFFSET ?""",
                [*params, limit, offset],
            ).fetchall()
        return {"total": total, "items": [dict(r) for r in rows]}

    def conversation(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT id, created_at, lang, question, answer, status, model, latency_ms, rating, tier, cost_usd
                   FROM messages WHERE conversation_id = ? ORDER BY id""",
                (conversation_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def export_rows(self, filters: Filters):
        where, params = filters.where()
        with self._connect() as db:
            yield from db.execute(
                f"""SELECT id, created_at, conversation_id, lang, status, rating, model, tier, cost_usd,
                           latency_ms, question, answer FROM messages{where} ORDER BY id""",
                params,
            ).fetchall()
