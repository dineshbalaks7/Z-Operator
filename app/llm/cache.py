"""User-isolated LLM response cache backed by SQLite."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.security import canonical_hash
from app.db.models import LLMCacheEntryRecord


def _normalize_for_cache(text: str) -> str:
    """Normalize whitespace and casing so trivial formatting changes still hit cache."""
    collapsed = re.sub(r"\s+", " ", text.strip())
    return collapsed.lower()


def build_cache_key(
    *,
    user_id: str,
    operation: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    namespace: str = "",
) -> str:
    """Deterministic SHA-256 cache key scoped to user_id, model, and normalized prompt."""
    return canonical_hash(
        {
            "user_id": user_id,
            "operation": operation,
            "model": model,
            "namespace": namespace,
            "system": _normalize_for_cache(system_prompt),
            "prompt": _normalize_for_cache(user_prompt),
        }
    )


class LLMCache:
    def __init__(self, ttl_seconds: int = 86400, enabled: bool = True) -> None:
        self.ttl_seconds = ttl_seconds
        self.enabled = enabled

    def get(self, db: Session, *, user_id: str, cache_key: str) -> dict[str, Any] | None:
        if not self.enabled or self.ttl_seconds <= 0:
            return None
        entry = (
            db.query(LLMCacheEntryRecord)
            .filter(
                LLMCacheEntryRecord.user_id == user_id,
                LLMCacheEntryRecord.cache_key == cache_key,
            )
            .first()
        )
        if not entry:
            return None
        expires_at = entry.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            db.delete(entry)
            db.commit()
            return None
        entry.hit_count += 1
        db.commit()
        return entry.response_json

    def set(
        self,
        db: Session,
        *,
        user_id: str,
        cache_key: str,
        operation: str,
        model: str,
        response_json: dict[str, Any],
        tokens_saved: int = 0,
    ) -> None:
        if not self.enabled or self.ttl_seconds <= 0:
            return
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=self.ttl_seconds)
        existing = (
            db.query(LLMCacheEntryRecord)
            .filter(
                LLMCacheEntryRecord.user_id == user_id,
                LLMCacheEntryRecord.cache_key == cache_key,
            )
            .first()
        )
        if existing:
            existing.response_json = response_json
            existing.tokens_saved = tokens_saved
            existing.expires_at = expires_at
        else:
            db.add(
                LLMCacheEntryRecord(
                    user_id=user_id,
                    cache_key=cache_key,
                    operation=operation,
                    model=model,
                    response_json=response_json,
                    tokens_saved=tokens_saved,
                    expires_at=expires_at,
                )
            )
        db.commit()
