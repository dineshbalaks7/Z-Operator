"""Browser session schemas."""

from __future__ import annotations

from datetime import datetime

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
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
