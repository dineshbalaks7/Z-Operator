"""Tests for Module 7: Human Approval, Risk Policy, URL Allowlist, and Action Hash Binding."""

from __future__ import annotations

import pytest

from app.browser.policy import enforce_no_auth_bypass, validate_destination_url
from app.core.exceptions import (
    AuthorizationError,
    ManualInterventionRequiredError,
    PolicyViolationError,
)
from app.schemas.dom import DOMSnapshot
from app.schemas.plan import ActionStep, ActionType, RiskLevel
from app.security.approval import (
    classify_action_risk,
    compute_action_hash,
    create_approval_request,
    decide_approval,
    verify_approved_action,
)


def test_risk_classification_policy():
    nav = ActionStep(step_index=0, action_type=ActionType.NAVIGATE, target="http://127.0.0.1:8000")
    assert classify_action_risk(nav)[:2] == (RiskLevel.LOW, False)

    ext = ActionStep(step_index=1, action_type=ActionType.PAGINATE_AND_EXTRACT, target="table")
    assert classify_action_risk(ext)[:2] == (RiskLevel.LOW, False)

    delete = ActionStep(step_index=2, action_type=ActionType.DELETE, target="#btn-delete")
    assert classify_action_risk(delete)[:2] == (RiskLevel.HIGH, True)

    submit = ActionStep(step_index=3, action_type=ActionType.SUBMIT, target="#submit-enquiry")
    assert classify_action_risk(submit)[:2] == (RiskLevel.HIGH, True)

    email = ActionStep(step_index=4, action_type=ActionType.SEND_COMMUNICATION, target="#send")
    assert classify_action_risk(email)[:2] == (RiskLevel.HIGH, True)


def test_approval_bound_to_exact_action_hash_and_invalidates_on_change(db_session):
    from app.db.models import TaskRecord

    task = TaskRecord(user_id="user-a", instruction="Delete ENQ-1001", status="awaiting_approval")
    db_session.add(task)
    db_session.commit()

    step = ActionStep(
        step_index=0,
        action_type=ActionType.DELETE,
        description="Delete ENQ-1001",
        target="#delete-1001",
    )
    req = create_approval_request(
        db_session,
        task_id=task.id,
        user_id="user-a",
        step=step,
        risk_level=RiskLevel.HIGH,
        reason="Deletion requires approval",
    )

    # Other user cannot approve
    with pytest.raises(AuthorizationError):
        decide_approval(db_session, approval_id=req.id, user_id="user-b", approve=True)

    # Owner approves exact action hash
    approved = decide_approval(
        db_session,
        approval_id=req.id,
        user_id="user-a",
        approve=True,
        expected_action_hash=compute_action_hash(step),
    )
    assert approved.status == "approved"
    assert verify_approved_action(db_session, task_id=task.id, step=step) is not None

    # Mutated target MUST invalidate approval!
    mutated = step.model_copy(update={"target": "#delete-1002"})
    assert verify_approved_action(db_session, task_id=task.id, step=mutated) is None
    db_session.refresh(approved)
    assert approved.status == "invalidated"


def test_url_allowlist_and_captcha_guard():
    assert validate_destination_url("http://127.0.0.1:8000/demo-crm", ["127.0.0.1"])
    with pytest.raises(PolicyViolationError):
        validate_destination_url("https://evil.example.com/phish", ["127.0.0.1"])
    with pytest.raises(PolicyViolationError):
        validate_destination_url("javascript:alert(1)", ["127.0.0.1"])

    with pytest.raises(ManualInterventionRequiredError):
        enforce_no_auth_bypass(DOMSnapshot(url="http://127.0.0.1", has_captcha=True))
    with pytest.raises(ManualInterventionRequiredError):
        enforce_no_auth_bypass(DOMSnapshot(url="http://127.0.0.1", has_mfa_prompt=True))
