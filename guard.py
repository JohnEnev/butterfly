"""
Credit-protection helpers for Butterfly's public routes.

- `is_admin(headers)`: True only when the ADMIN_TOKEN env var is set and the request
  carries a matching `X-Admin-Token` header (constant-time compare). Only admins may
  force-refresh caches that would trigger paid Espresso / Tavily calls.
- `RateLimiter`: simple in-memory sliding-window limiter keyed per client IP plus a
  per-process global ceiling. On Vercel every warm instance keeps its own window,
  which is fine for a hackathon demo: it bounds spend per instance.

Pure Python stdlib only.
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections import deque
from typing import Any, Mapping


def is_admin(headers: Mapping[str, Any] | Any) -> bool:
    expected = os.environ.get("ADMIN_TOKEN", "").strip()
    if not expected:
        return False
    supplied = ""
    try:
        supplied = str(headers.get("X-Admin-Token") or "").strip()
    except AttributeError:
        return False
    if not supplied:
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def client_ip(handler: Any) -> str:
    """Best-effort client IP. Trust X-Forwarded-For only when running behind Vercel's proxy."""
    if os.environ.get("VERCEL"):
        fwd = str(handler.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if fwd:
            return fwd
        real = str(handler.headers.get("X-Real-IP") or "").strip()
        if real:
            return real
    try:
        return str(handler.client_address[0])
    except Exception:
        return "unknown"


class RateLimiter:
    """Sliding-window limiter: `per_ip` events per `window_s` per IP, `global_max` overall."""

    def __init__(self, per_ip: int, window_s: float, global_max: int, global_window_s: float = 3600.0) -> None:
        self.per_ip = int(per_ip)
        self.window_s = float(window_s)
        self.global_max = int(global_max)
        self.global_window_s = float(global_window_s)
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}
        self._global: deque[float] = deque()

    @staticmethod
    def _prune(q: deque[float], horizon: float) -> None:
        while q and q[0] <= horizon:
            q.popleft()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune(self._global, now - self.global_window_s)
            if len(self._global) >= self.global_max:
                return False
            q = self._hits.setdefault(key, deque())
            self._prune(q, now - self.window_s)
            if len(q) >= self.per_ip:
                return False
            q.append(now)
            self._global.append(now)
            # Opportunistic cleanup so the dict cannot grow without bound
            if len(self._hits) > 5000:
                for k in [k for k, v in self._hits.items() if not v]:
                    self._hits.pop(k, None)
            return True


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def build_limiters() -> dict[str, RateLimiter]:
    """Limits for routes that can reach a paid or remote API (only consumed on cache misses)."""
    return {
        # Espresso: a live chart takes ~10-60 s and costs credits
        "espresso": RateLimiter(
            per_ip=_env_int("RL_ESPRESSO_PER_IP", 3),
            window_s=600.0,
            global_max=_env_int("RL_ESPRESSO_GLOBAL_PER_HOUR", 20),
        ),
        "tavily": RateLimiter(
            per_ip=_env_int("RL_TAVILY_PER_IP", 4),
            window_s=600.0,
            global_max=_env_int("RL_TAVILY_GLOBAL_PER_HOUR", 20),
        ),
        "clickhouse": RateLimiter(
            per_ip=_env_int("RL_CLICKHOUSE_PER_IP", 6),
            window_s=600.0,
            global_max=_env_int("RL_CLICKHOUSE_GLOBAL_PER_HOUR", 120),
        ),
    }
