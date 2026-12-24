"""LLM usage statistics APIs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.core.security import get_current_user
from app.db.models import LLMCacheEntryRecord, LLMUsageLogRecord
from app.schemas.llm import LLMStatsResponse, LLMUsageLogResponse

router = APIRouter(prefix="/api/v1/usage", tags=["LLM Usage"])


@router.get("/llm", response_model=LLMStatsResponse)
def get_llm_usage_stats(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LLMStatsResponse:
    logs = (
        db.query(LLMUsageLogRecord)
        .filter(LLMUsageLogRecord.user_id == user_id)
        .all()
    )
    total_calls = sum(1 for lg in logs if not lg.cache_hit)
    successful = sum(1 for lg in logs if lg.status == "success")
    failed = sum(1 for lg in logs if lg.status == "error")
    rate_limited = sum(1 for lg in logs if lg.status == "rate_limited")
    cache_hits = sum(1 for lg in logs if lg.cache_hit)
    prompt_tokens = sum(lg.prompt_tokens or 0 for lg in logs)
    completion_tokens = sum(lg.completion_tokens or 0 for lg in logs)
    total_tokens = sum(lg.total_tokens or 0 for lg in logs)

    saved_row = (
        db.query(func.coalesce(func.sum(LLMCacheEntryRecord.tokens_saved * LLMCacheEntryRecord.hit_count), 0))
        .filter(LLMCacheEntryRecord.user_id == user_id)
        .scalar()
    )
    return LLMStatsResponse(
        total_calls=total_calls,
        successful_calls=successful,
        failed_calls=failed,
        rate_limited_calls=rate_limited,
        cache_hits=cache_hits,
        total_prompt_tokens=prompt_tokens,
        total_completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        tokens_saved_by_cache=int(saved_row or 0),
        provider=settings.llm_provider,
        model=settings.llm_model,
    )


@router.get("/llm/logs", response_model=list[LLMUsageLogResponse])
def list_llm_usage_logs(
    limit: int = Query(default=50, ge=1, le=200),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[LLMUsageLogResponse]:
    logs = (
        db.query(LLMUsageLogRecord)
        .filter(LLMUsageLogRecord.user_id == user_id)
        .order_by(LLMUsageLogRecord.created_at.desc())
        .limit(limit)
        .all()
    )
    return [LLMUsageLogResponse.model_validate(lg) for lg in logs]
