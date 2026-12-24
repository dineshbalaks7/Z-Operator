"""Phase 2 tests: Workflow Memory, Versioning, Isolation, and Teach Mode."""

from __future__ import annotations

import pytest

from app.core.exceptions import AuthorizationError, PolicyViolationError, ValidationFailedError
from app.db.models import TaskRecord
from app.schemas.plan import ActionType, RiskLevel
from app.schemas.workflow import (
    TeachRecordEventRequest,
    WorkflowActionStep,
    WorkflowCreateRequest,
    WorkflowParameterDef,
    WorkflowUpdateRequest,
)
from app.workflows.service import (
    create_workflow,
    duplicate_workflow,
    get_owned_workflow,
    match_workflow_exact,
    promote_verified_task_to_workflow,
    update_workflow,
    validate_and_substitute_params,
)
from app.workflows.teach import (
    append_recorded_event,
    save_recording_as_workflow,
    set_recording_status,
    start_recording,
)


def test_workflow_crud_versioning_sanitization_and_isolation(db_session):
    wf = create_workflow(
        db_session,
        user_id="user-a",
        payload=WorkflowCreateRequest(
            name="CRM Export",
            description="Filter and export enquiries",
            allowed_domains=["127.0.0.1"],
            parameters_schema=[
                WorkflowParameterDef(name="status", required=True, default="Pending", param_type="select")
            ],
            actions=[
                WorkflowActionStep(
                    step_index=0,
                    action_type=ActionType.SELECT_OPTION,
                    target="#status-filter",
                    value="{{status}}",
                ),
                WorkflowActionStep(
                    step_index=1,
                    action_type=ActionType.TYPE,
                    target="#account-password",
                    label="Password",
                    value="TOP-SECRET-123",
                ),
            ],
        ),
    )
    assert wf.version == 1
    # Sensitive password value MUST be stripped!
    assert wf.actions_json[1]["value"] is None

    # Exact workflow matching
    matched = match_workflow_exact(db_session, user_id="user-a", instruction="crm export")
    assert matched is not None and matched.id == wf.id

    # Cross-user isolation
    with pytest.raises(AuthorizationError):
        get_owned_workflow(db_session, wf.id, "user-b")

    # Update bumps version and records history
    updated = update_workflow(
        db_session,
        workflow_id=wf.id,
        user_id="user-a",
        payload=WorkflowUpdateRequest(description="Updated desc", change_note="v2 tweak"),
    )
    assert updated.version == 2
    assert len(updated.versions) == 2

    # Duplicate creates independent copy
    copy = duplicate_workflow(db_session, workflow_id=wf.id, user_id="user-a")
    assert copy.id != wf.id
    assert "(Copy)" in copy.name

    # Parameter substitution
    resolved, actions = validate_and_substitute_params(wf, {"status": "Resolved"})
    assert resolved["status"] == "Resolved"
    assert actions[0]["value"] == "Resolved"

    # Missing required param without default raises ValidationFailedError
    wf_req = create_workflow(
        db_session,
        user_id="user-a",
        payload=WorkflowCreateRequest(
            name="Needs Param",
            parameters_schema=[WorkflowParameterDef(name="customer_id", required=True)],
            actions=[],
        ),
    )
    with pytest.raises(ValidationFailedError):
        validate_and_substitute_params(wf_req, {})


def test_only_verified_completed_tasks_can_be_promoted(db_session):
    unverified = TaskRecord(
        user_id="user-a",
        instruction="Do stuff",
        status="completed",
        verification_json={"verified": False},
        plan_json={"steps": [{"step_index": 0, "action_type": "navigate", "target": "http://127.0.0.1"}]},
    )
    db_session.add(unverified)
    db_session.commit()
    with pytest.raises(PolicyViolationError):
        promote_verified_task_to_workflow(db_session, task_id=unverified.id, user_id="user-a", name="Bad WF")

    verified = TaskRecord(
        user_id="user-a",
        instruction="Do verified stuff",
        status="completed",
        verification_json={"verified": True},
        plan_json={"steps": [{"step_index": 0, "action_type": "navigate", "target": "http://127.0.0.1"}]},
    )
    db_session.add(verified)
    db_session.commit()
    wf = promote_verified_task_to_workflow(db_session, task_id=verified.id, user_id="user-a", name="Good WF")
    assert wf.source_task_id == verified.id


def test_teach_mode_deduplicates_redacts_secrets_and_parameterizes(db_session):
    rec = start_recording(
        db_session,
        user_id="user-a",
        name="Filter Pending Enquiries",
        start_url="http://127.0.0.1:8000/demo-crm/enquiries",
    )
    # Consecutive inputs on same selector -> only final value kept!
    append_recorded_event(
        db_session,
        recording_id=rec.id,
        user_id="user-a",
        event=TeachRecordEventRequest(
            event_type="input",
            url="http://127.0.0.1:8000/demo-crm/enquiries",
            selector="#search-input",
            label="Search",
            value="P",
        ),
    )
    append_recorded_event(
        db_session,
        recording_id=rec.id,
        user_id="user-a",
        event=TeachRecordEventRequest(
            event_type="input",
            url="http://127.0.0.1:8000/demo-crm/enquiries",
            selector="#search-input",
            label="Search",
            value="Priya",
        ),
    )
    # Password event MUST be redacted and NOT recorded!
    append_recorded_event(
        db_session,
        recording_id=rec.id,
        user_id="user-a",
        event=TeachRecordEventRequest(
            event_type="input",
            url="http://127.0.0.1:8000/demo-crm/login",
            selector="#password",
            input_type="password",
            label="Password",
            value="super-secret-password",
        ),
    )
    # Select option + click
    append_recorded_event(
        db_session,
        recording_id=rec.id,
        user_id="user-a",
        event=TeachRecordEventRequest(
            event_type="select",
            url="http://127.0.0.1:8000/demo-crm/enquiries",
            selector="#status-filter",
            label="Status Filter",
            value="Pending",
        ),
    )
    set_recording_status(db_session, recording_id=rec.id, user_id="user-a", new_status="paused")
    with pytest.raises(PolicyViolationError):
        append_recorded_event(
            db_session,
            recording_id=rec.id,
            user_id="user-a",
            event=TeachRecordEventRequest(event_type="click", selector="#btn"),
        )
    set_recording_status(db_session, recording_id=rec.id, user_id="user-a", new_status="recording")
    append_recorded_event(
        db_session,
        recording_id=rec.id,
        user_id="user-a",
        event=TeachRecordEventRequest(
            event_type="click",
            url="http://127.0.0.1:8000/demo-crm/enquiries",
            selector="#apply-filter",
            accessible_name="Apply Filter",
        ),
    )
    set_recording_status(db_session, recording_id=rec.id, user_id="user-a", new_status="stopped")

    saved_rec, wf = save_recording_as_workflow(
        db_session, recording_id=rec.id, user_id="user-a", parameterize_inputs=True
    )
    assert saved_rec.redacted_count == 1
    assert saved_rec.status == "saved"
    assert "super-secret-password" not in str(wf.actions_json)
    assert "super-secret-password" not in str(wf.parameters_schema_json)
    # Should have: navigate, input (deduped -> Priya), select (Pending), click
    assert len(wf.actions_json) == 4
    param_defaults = {p["name"]: p["default"] for p in wf.parameters_schema_json}
    assert "Priya" in param_defaults.values()
    assert "Pending" in param_defaults.values()
