"""Request validation helpers: input sanitising, history trimming and rate limiting."""

from __future__ import annotations

import re
import time
from collections import defaultdict, deque
from threading import Lock

_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def detect_language(text: str) -> str:
    """Return "ar" if the text is mostly Arabic script, otherwise "en"."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return "en"
    arabic = sum(1 for ch in letters if _ARABIC.match(ch))
    return "ar" if arabic / len(letters) >= 0.3 else "en"


def has_meaningful_text(text: str) -> bool:
    """False for input with fewer than two letters or one repeated letter (e.g. "???", "ttttt")."""
    letters = [ch.lower() for ch in text if ch.isalpha()]
    return len(letters) >= 2 and len(set(letters)) > 1


def normalize_question(text: str) -> str:
    """Cache key for a question: lower-case words only, so punctuation/spacing differences match."""
    return " ".join(re.findall(r"\w+", text.lower()))


def clean_text(text: str, max_chars: int) -> str:
    """Strip control characters and surrounding whitespace, then truncate."""
    return _CONTROL.sub("", text).strip()[:max_chars]


def trim_history(messages: list[dict[str, str]], max_turns: int) -> list[dict[str, str]]:
    """Keep the last ``max_turns`` user/assistant pairs, always ending with a user message."""
    allowed = [m for m in messages if m.get("role") in {"user", "assistant"} and m.get("content")]
    while allowed and allowed[0]["role"] != "user":
        allowed.pop(0)
    return allowed[-(max_turns * 2 - 1) :] if max_turns > 0 else allowed[-1:]


class RateLimiter:
    """Simple in-memory sliding-window limiter keyed by client id."""

    def __init__(self, limit: int, window_s: float = 60.0) -> None:
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window_s:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True
