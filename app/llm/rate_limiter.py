"""Concurrency limiter and Retry-After rate-limit handler for LLM requests."""

from __future__ import annotations

import asyncio
import time
from typing import Any


class LLMRateLimiter:
    """Enforces max concurrent LLM requests and tracks provider cooldown windows."""

    def __init__(self, max_concurrent: int = 1, max_wait_seconds: float = 10.0) -> None:
        self._semaphore = asyncio.Semaphore(max(1, max_concurrent))
        self._max_wait_seconds = max_wait_seconds
        self._cooldown_until: float = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        await self._semaphore.acquire()
        try:
            async with self._lock:
                wait_for = self._cooldown_until - time.monotonic()
            if wait_for > 0:
                await asyncio.sleep(min(wait_for, self._max_wait_seconds))
        except Exception:
            self._semaphore.release()
            raise

    def release(self) -> None:
        self._semaphore.release()

    async def set_cooldown(self, seconds: float) -> None:
        capped = max(0.0, min(seconds, self._max_wait_seconds))
        async with self._lock:
            target = time.monotonic() + capped
            if target > self._cooldown_until:
                self._cooldown_until = target

    @staticmethod
    def extract_retry_after(exc: Exception) -> float | None:
        """Best-effort extraction of Retry-After seconds from Groq/httpx exceptions."""
        response: Any = getattr(exc, "response", None)
        headers = getattr(response, "headers", None) if response is not None else None
        if headers:
            raw = headers.get("retry-after") or headers.get("Retry-After")
            if raw is not None:
                try:
                    return float(raw)
                except ValueError:
                    pass
        return None
