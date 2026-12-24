"""Task API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.approval import ApprovalRequestResponse
from app.schemas.extraction import ExtractionResultResponse, ScreenshotEvidenceResponse
from app.schemas.llm import LLMUsageLogResponse, LLMUsageSummary
from app.schemas.instruction import ReviewedEnquiry


class TaskCreateRequest(BaseModel):
    instruction: str = Field(min_length=3, max_length=2000)
    target_url: str | None = Field(default=None, max_length=1024)
    browser_session_id: str | None = None
    execute_immediately: bool = True
    fresh_plan: bool = False
    max_llm_calls: int | None = Field(default=None, ge=1, le=50)
    max_total_tokens: int | None = Field(default=None, ge=100, le=100000)
    headless: bool | None = None
    redact_screenshots: bool = False
    enquiry_fields: ReviewedEnquiry | None = None


class ActionLogResponse(BaseModel):
    id: str
    step_index: int
    action_type: str
    target: str | None = None
    parameters_json: dict[str, Any] | None = None
    risk_level: str
    status: str
    result_json: dict[str, Any] | None = None
    error_message: str | None = None
    duration_ms: float | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class TaskResponse(BaseModel):
    id: str
    user_id: str
    browser_session_id: str | None = None
    instruction: str
    target_url: str | None = None
    status: str
    current_node: str | None = None
    intent_json: dict[str, Any] | None = None
    plan_json: dict[str, Any] | None = None
    verification_json: dict[str, Any] | None = None
    clarification_question: str | None = None
    error_message: str | None = None
    llm_usage: LLMUsageSummary
    excel_download_url: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime


class TaskReviewResponse(BaseModel):
    task: TaskResponse
    actions: list[ActionLogResponse]
    approvals: list[ApprovalRequestResponse]
    extractions: list[ExtractionResultResponse]
    screenshots: list[ScreenshotEvidenceResponse]
    llm_logs: list[LLMUsageLogResponse]
