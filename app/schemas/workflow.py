"""Phase 2 schemas: Workflows, Teach Mode, Change Preview, Evidence Replay, Takeover, Recovery."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.plan import ActionType, RiskLevel


class WorkflowParameterDef(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    required: bool = True
    default: Any = None
    param_type: Literal["string", "number", "boolean", "select"] = "string"


class WorkflowActionStep(BaseModel):
    step_index: int = Field(ge=0)
    action_type: ActionType
    description: str = ""
    target: str | None = None
    fallback_locators: list[str] = Field(default_factory=list)
    role: str | None = None
    accessible_name: str | None = None
    label: str | None = None
    placeholder: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    value: Any = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False
    has_side_effect: bool = False


class WorkflowCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    description: str = ""
    allowed_domains: list[str] = Field(default_factory=list)
    parameters_schema: list[WorkflowParameterDef] = Field(default_factory=list)
    actions: list[WorkflowActionStep] = Field(default_factory=list)
    preconditions: dict[str, Any] = Field(default_factory=dict)
    postconditions: dict[str, Any] = Field(default_factory=dict)
    risk_level: RiskLevel = RiskLevel.LOW


class WorkflowUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = None
    allowed_domains: list[str] | None = None
    parameters_schema: list[WorkflowParameterDef] | None = None
    actions: list[WorkflowActionStep] | None = None
    preconditions: dict[str, Any] | None = None
    postconditions: dict[str, Any] | None = None
    risk_level: RiskLevel | None = None
    change_note: str = "Updated workflow"


class WorkflowResponse(BaseModel):
    id: str
    user_id: str
    name: str
    description: str
    allowed_domains_json: list[str]
    parameters_schema_json: list[dict[str, Any]]
    actions_json: list[dict[str, Any]]
    preconditions_json: dict[str, Any]
    postconditions_json: dict[str, Any]
    risk_level: str
    version: int
    source_task_id: str | None = None
    source_recording_id: str | None = None
    total_runs: int
    successful_runs: int
    failed_runs: int
    zero_llm_runs: int
    avg_duration_ms: float
    last_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    compiler: dict[str, Any] | None = None

    model_config = {"from_attributes": True}


class WorkflowVersionResponse(BaseModel):
    id: str
    workflow_id: str
    version: int
    change_note: str
    snapshot_json: dict[str, Any]
    created_by: str
    created_at: datetime

    model_config = {"from_attributes": True}


class WorkflowValidateParamsRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class WorkflowExecuteRequest(BaseModel):
    prepare_only: bool = False
    params: dict[str, Any] = Field(default_factory=dict)
    browser_session_id: str | None = None
    allow_self_healing: bool = True
    redact_screenshots: bool = False


class TeachStartRequest(BaseModel):
    name: str = Field(default="Untitled Recording", max_length=160)
    start_url: str | None = None
    browser_session_id: str | None = None
    headless: bool = True


class TeachRecordEventRequest(BaseModel):
    """Manual/API event injection for recording tests and external hooks."""

    event_type: Literal["navigate", "click", "input", "select", "submit", "tab_change"]
    url: str = ""
    selector: str | None = None
    fallback_locators: list[str] = Field(default_factory=list)
    tag: str | None = None
    input_type: str | None = None
    role: str | None = None
    accessible_name: str | None = None
    label: str | None = None
    placeholder: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    value: str | None = None


class TeachSaveWorkflowRequest(BaseModel):
    name: str | None = None
    description: str = "Recorded via Teach Mode"
    parameterize_inputs: bool = True
    postconditions: dict[str, Any] = Field(default_factory=dict)


class TeachRecordingResponse(BaseModel):
    id: str
    user_id: str
    browser_session_id: str | None = None
    name: str
    start_url: str | None = None
    status: str
    raw_events_json: list[dict[str, Any]]
    converted_actions_json: list[dict[str, Any]]
    redacted_count: int
    saved_workflow_id: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ChangePreviewCreateRequest(BaseModel):
    task_id: str | None = None
    step_index: int = 0
    action_type: ActionType
    target_url: str
    target_selector: str | None = None
    target_record: str | None = None
    existing_values: dict[str, Any] = Field(default_factory=dict)
    proposed_values: dict[str, Any] = Field(default_factory=dict)
    description: str = ""
    request_approval: bool = True


class ChangePreviewResponse(BaseModel):
    id: str
    task_id: str | None = None
    step_index: int
    target_application: str
    target_page: str
    proposed_operation: str
    target_record: str | None = None
    existing_values_json: dict[str, Any]
    proposed_values_json: dict[str, Any]
    risk_level: str
    consequences_json: list[str]
    manual_review_required: bool
    action_hash: str
    state_hash: str
    status: str
    approval_id: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class EvidenceTimelineEntryResponse(BaseModel):
    id: str
    task_id: str
    step_index: int
    event_type: str
    source_url: str | None = None
    action_performed: str
    before_screenshot_id: str | None = None
    after_screenshot_id: str | None = None
    before_screenshot_url: str | None = None
    after_screenshot_url: str | None = None
    verification_json: dict[str, Any] | None = None
    extraction_ref_id: str | None = None
    recovery_attempt_id: str | None = None
    approval_id: str | None = None
    details_json: dict[str, Any]
    created_at: datetime


class ExecutionReplayResponse(BaseModel):
    task_id: str
    mode: Literal["historical_replay"] = "historical_replay"
    re_executed: bool = False
    status: str
    timeline: list[EvidenceTimelineEntryResponse]


class TakeoverPauseRequest(BaseModel):
    reason: str = "Manual user intervention requested"


class TakeoverResumeRequest(BaseModel):
    notes: str | None = None
    expected_url_contains: str | None = None


class TakeoverResponse(BaseModel):
    id: str
    task_id: str
    browser_session_id: str | None = None
    status: str
    reason: str
    paused_at_url: str | None = None
    resumed_at_url: str | None = None
    resumed_dom_hash: str | None = None
    notes: str | None = None
    started_at: datetime
    ended_at: datetime | None = None

    model_config = {"from_attributes": True}


class RecoveryAttemptResponse(BaseModel):
    id: str
    task_id: str | None = None
    workflow_id: str | None = None
    step_index: int
    original_target: str
    resolved_target: str | None = None
    layer_used: str
    confidence: float
    used_llm: bool
    outcome: str
    reason: str
    created_at: datetime

    model_config = {"from_attributes": True}


class LocatorProposalResponse(BaseModel):
    id: str
    workflow_id: str
    task_id: str | None = None
    step_index: int
    original_locator: str
    proposed_locator: str
    recovery_layer: str
    confidence: float
    used_llm: bool
    status: str
    created_at: datetime
    promoted_at: datetime | None = None

    model_config = {"from_attributes": True}


class RecoveryStatsResponse(BaseModel):
    total_attempts: int
    succeeded: int
    failed: int
    ambiguous_blocked: int
    llm_assisted: int
    deterministic_recovered: int
    by_layer: dict[str, int]
    promoted_proposals: int
