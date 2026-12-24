"""Common response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str = "ok"
    app_name: str
    version: str
    llm_provider: str
    llm_model: str
    timestamp: datetime


class ErrorResponse(BaseModel):
    error: str
    message: str
    details: dict[str, Any] = {}
    path: str | None = None
