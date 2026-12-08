"""Sliding-window rate limit, in memory (one web process). Used for the staff chatbot (per user) and for failed
sign-ins (per IP address). Customer messages are never rate-limited away: a flood still becomes tickets, it is
only routed to a person instead of the agent (tickets/service.py)."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimit:
    def __init__(self, limit: int, seconds: float):
        self.limit, self.seconds = limit, seconds
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def _trim(self, q: deque, now: float) -> None:
        while q and q[0] <= now - self.seconds:
            q.popleft()

    def allow(self, key: str) -> bool:
        """Count one hit for `key`; False if it is over the limit (the hit is not counted then)."""
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            self._trim(q, now)
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True

    def blocked(self, key: str) -> bool:
        """Over the limit, without counting a hit."""
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            self._trim(q, now)
            return len(q) >= self.limit

    def add(self, key: str) -> None:
        with self.lock:
            self.hits[key].append(time.monotonic())
