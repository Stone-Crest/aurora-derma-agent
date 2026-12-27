"""Tiny in-memory rate limiter (one server process). Protects the OpenAI bill and the SMS bill from abuse."""

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()
        self._next_cleanup = 0

    def allow(self, key, limit, window_seconds, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] >= window_seconds:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if now >= self._next_cleanup:
                self._next_cleanup = now + 60  # forget keys that have gone quiet
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= 3600]:
                    del self._hits[k]
            return True

    def clear(self):
        with self._lock:
            self._hits.clear()


chat_limiter = RateLimiter()
otp_limiter = RateLimiter()
