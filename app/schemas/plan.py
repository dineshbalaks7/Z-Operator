"""Intent, TaskPlan, ActionStep, and VerificationRule schemas."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class RiskLevel(str, Enum):
    LOW = "low"          # Read-only navigation, filtering, extraction, screenshots
    MEDIUM = "medium"    # Filling non-sensitive drafts / local state changes
    HIGH = "high"        # Submissions, external communications, deletions, sensitive edits


class ActionType(str, Enum):
    NAVIGATE = "navigate"
    CLICK = "click"
    TYPE = "type"
    FILL_FORM = "fill_form"
    SELECT_OPTION = "select_option"
    SCROLL = "scroll"
    SWITCH_TAB = "switch_tab"
    NEW_TAB = "new_tab"
    CLOSE_TAB = "close_tab"
    SCREENSHOT = "screenshot"
    EXTRACT_TABLE = "extract_table"
    PAGINATE_AND_EXTRACT = "paginate_and_extract"
    WAIT = "wait"
    VERIFY_TEXT = "verify_text"
    EXPORT_EXCEL = "export_excel"
    SUBMIT = "submit"
    DELETE = "delete"
    SEND_COMMUNICATION = "send_communication"
    BATCH = "batch"


class ActionStep(BaseModel):
    step_index: int = Field(ge=0)
    action_type: ActionType
    description: str = Field(default="", max_length=300)
    target: str | None = Field(default=None, description='Navigation URL for navigate/new_tab; observed selector or element ref for element actions. Never a URL for submit.')
    value: Any = Field(default=None, description='Text for type, exact option label for select_option, or selector-to-value object for fill_form.')
    parameters: dict[str, Any] = Field(default_factory=dict)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False
    verification_hint: str | None = None


class IntentUnderstanding(BaseModel):
    intent: Literal[
        "extract_data",
        "navigate",
        "filter_and_extract",
        "fill_form",
        "submit_action",
        "delete_action",
        "send_message",
        "multi_step",
        "clarification_needed",
        "unsupported",
    ]
    summary: str = Field(default="", max_length=300)
    target_url: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class TaskPlan(BaseModel):
    """Compact structured plan returned by deterministic router or single LLM call."""

    intent: IntentUnderstanding
    steps: list[ActionStep] = Field(default_factory=list)
    expected_outcome: str = Field(default="", max_length=300)
    verification_rules: dict[str, Any] = Field(default_factory=dict)
    export_excel: bool = False
    planner_source: Literal["deterministic", "llm", "cache"] = "deterministic"

    @model_validator(mode='after')
    def validate_executable_steps(self):
        # ActionStep is also used for non-executing resource/change previews.
        # Executable browser contracts belong to the plan, preserving those APIs.
        for step in self.steps:
            if step.action_type in {ActionType.NAVIGATE, ActionType.NEW_TAB} and not step.target:
                raise ValueError(f'Step {step.step_index}: navigation requires a URL in target, not target_url.')
            if step.action_type == ActionType.FILL_FORM and (not isinstance(step.value, dict) or not step.value
                    or any(not isinstance(key, str) or not key.strip() for key in step.value)):
                raise ValueError(f'Step {step.step_index}: fill_form.value must be a nonempty selector-to-value object; use type for one text field.')
            if step.action_type in {ActionType.SUBMIT, ActionType.DELETE, ActionType.SEND_COMMUNICATION}:
                if step.target and step.target.lower().startswith(('http://', 'https://')):
                    raise ValueError(f'Step {step.step_index}: modifying action target must be an observed element selector, not a URL.')
        return self

    @field_validator("verification_rules", mode="before")
    @classmethod
    def coerce_verification_rules(cls, value: Any) -> dict[str, Any]:
        if value is None or value == []:
            return {}
        return value
