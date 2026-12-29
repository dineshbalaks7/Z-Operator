"""Revenue Leak Radar API endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.core.security import get_current_user, get_raw_api_key
from app.productivity.radar import fetch_live_radar

router = APIRouter(prefix="/api/v1/radar", tags=["Revenue Leak Radar"])


@router.get("")
def get_revenue_leak_radar(
    stale_days: int = Query(default=7, ge=1, le=90),
    user_id: str = Depends(get_current_user),
    raw_api_key: str = Depends(get_raw_api_key),
) -> dict:
    """Compute proactive CRM revenue leak alerts using the caller's own Z-CRM API key."""
    return fetch_live_radar(raw_api_key=raw_api_key, stale_days=stale_days)
