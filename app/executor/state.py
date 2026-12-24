"""LangGraph state definition for Z-Operator task execution."""

from __future__ import annotations

from typing import Any, TypedDict


class ExecutorState(TypedDict, total=False):
    task_id: str
    user_id: str
    browser_session_id: str
    instruction: str
    target_url: str | None
    headless: bool
    redact_screenshots: bool

    # Planning & cache
    fresh_plan: bool
    cache_checked: bool
    plan_dict: dict[str, Any] | None
    intent_dict: dict[str, Any] | None
    steps: list[dict[str, Any]]
    current_step_idx: int

    # Observation & loop guard
    dom_snapshot_dict: dict[str, Any] | None
    last_action_fingerprint: str | None
    loop_repeat_count: int
    total_actions_executed: int

    # Extraction & evidence
    latest_extraction_id: str | None
    latest_raw_extraction: dict[str, Any] | None
    excel_file_path: str | None

    # Recovery & outcome
    recovery_attempts: int
    last_error: str | None
    verification_dict: dict[str, Any] | None
    status: str
    clarification_question: str | None
    approval_id: str | None
    deadline_monotonic: float
    next_route: str
