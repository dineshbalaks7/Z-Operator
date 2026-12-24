"""Human approval schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ApprovalRequestResponse(BaseModel):
    id: str
    task_id: str
    step_index: int
    action_type: str
    risk_level: str
    reason: str
    proposed_action_json: dict[str, Any]
    action_hash: str
    status: str
    decided_by: str | None = None
    decision_note: str | None = None
    expires_at: datetime
    decided_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ApprovalDecisionRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)
    expected_action_hash: str | None = Field(
        default=None,
        description="Optional exact action hash to verify the approved action has not changed.",
    )
