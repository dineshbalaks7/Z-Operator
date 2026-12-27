"""Browser session schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class BrowserSessionCreate(BaseModel):
    name: str = Field(default="default", max_length=120)
    headless: bool = True
    persistent: bool = True


class BrowserSessionResponse(BaseModel):
    id: str
    user_id: str
    name: str
    headless: bool
    persistent: bool
    current_url: str | None = None
    status: str
    is_live: bool = False
    runtime_state: Literal["live", "stale", "closed"] = "closed"
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class BrowserSessionCapacityResponse(BaseModel):
    max_sessions: int
    total_live_sessions: int
    own_live_sessions: int
    other_live_sessions: int
    available_slots: int
    persisted_active_count: int
    stale_active_count: int
    closed_count: int
    total_persisted_count: int
