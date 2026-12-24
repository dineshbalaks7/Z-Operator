"""Phase 2 tests: 7-layer Self-Healing, Ambiguity Guard, Change Preview & Security Hardening."""

from __future__ import annotations

import pytest

from app.browser.healing import recover_element_layered, resolve_element_deterministically
from app.browser.policy import (
    validate_action_allowed,
    validate_no_cross_domain_transfer,
    validate_upload_blocked,
)
from app.core.exceptions import PolicyViolationError
from app.db.models import ApprovalRequestRecord, TaskRecord
from app.llm.gateway import LLMGateway
from app.schemas.dom import DOMSnapshot, InteractiveElement
from app.schemas.plan import ActionType
from app.schemas.workflow import WorkflowActionStep
from app.security.preview import create_change_preview, validate_preview_state_unchanged
from tests.conftest import FakeGroqClient


def test_self_healing_layers_and_ambiguity_protection():
    snap = DOMSnapshot(
        url="http://127.0.0.1:8000/demo-crm/enquiries?variant=v2",
        elements=[
            InteractiveElement(
                ref_id="e1",
                tag="select",
                role="combobox",
                name="Status Filter",
                selector="#status-filter-renamed",
            ),
            InteractiveElement(
                ref_id="e2",
                tag="button",
                role="button",
                name="Apply Filter",
                selector="#filter-go-btn",
            ),
        ],
    )

    # Layer 2: Fallback locator match
    step_fb = WorkflowActionStep(
        step_index=0,
        action_type=ActionType.SELECT_OPTION,
        target="#old-status",
        fallback_locators=["#status-filter-renamed"],
    )
    r_fb = resolve_element_deterministically(step_fb, snap)
    assert r_fb.outcome == "recovered"
    assert r_fb.layer_used == "fallback_locator"
    assert r_fb.used_llm is False

    # Layer 3: Accessible role + name match (when ID changed!)
    step_role = WorkflowActionStep(
        step_index=1,
        action_type=ActionType.CLICK,
        target="#apply-filter",
        role="button",
        accessible_name="Apply Filter",
    )
    r_role = resolve_element_deterministically(step_role, snap)
    assert r_role.outcome == "recovered"
    assert r_role.layer_used == "accessible_role_name"
    assert r_role.resolved_selector == "#filter-go-btn"
    assert r_role.used_llm is False

    # Ambiguity protection: two identical buttons MUST NOT be guessed!
    ambig_snap = DOMSnapshot(
        url="http://127.0.0.1:8000/demo-crm/enquiries",
        elements=[
            InteractiveElement(ref_id="e1", tag="button", role="button", name="Delete", selector="#del-1"),
            InteractiveElement(ref_id="e2", tag="button", role="button", name="Delete", selector="#del-2"),
        ],
    )
    step_del = WorkflowActionStep(
        step_index=2,
        action_type=ActionType.CLICK,
        target="#del-missing",
        role="button",
        accessible_name="Delete",
    )
    r_ambig = resolve_element_deterministically(step_del, ambig_snap)
    assert r_ambig.outcome == "ambiguous"
    assert r_ambig.resolved_selector is None


@pytest.mark.asyncio
async def test_self_healing_llm_fallback_only_when_needed(test_settings, db_session):
    snap = DOMSnapshot(
        url="http://127.0.0.1:8000/demo-crm",
        elements=[
            InteractiveElement(ref_id="e9", tag="button", role="button", name="Go", selector="#mystery-btn"),
        ],
    )
    client = FakeGroqClient(
        responses=[
            {"content": {"ref_id": "e9", "confidence": 0.85, "reason": "Only matching action button"}}
        ]
    )
    gateway = LLMGateway(test_settings, client=client)
    step = WorkflowActionStep(
        step_index=0,
        action_type=ActionType.CLICK,
        target="#totally-missing",
        description="Proceed to next view",
    )
    res = await recover_element_layered(
        db_session,
        user_id="user-a",
        step=step,
        snapshot=snap,
        gateway=gateway,
        allow_llm=True,
    )
    assert res.outcome == "recovered"
    assert res.layer_used == "llm_assisted"
    assert res.resolved_selector == "#mystery-btn"
    assert res.used_llm is True
    assert len(client.calls) == 1  # Exactly 1 bounded LLM call!


def test_change_preview_and_state_invalidation(db_session):
    task = TaskRecord(user_id="user-a", instruction="Update ENQ-1001", status="awaiting_approval")
    db_session.add(task)
    db_session.commit()

    preview = create_change_preview(
        db_session,
        user_id="user-a",
        task_id=task.id,
        step_index=0,
        action_type=ActionType.SUBMIT,
        target_url="http://127.0.0.1:8000/demo-crm/enquiries/1001",
        target_record="ENQ-1001",
        existing_values={"status": "Pending"},
        proposed_values={"status": "Resolved"},
        request_approval=True,
    )
    assert preview.approval_id is not None
    assert preview.risk_level == "high"
    assert any("Pending" in c and "Resolved" in c for c in preview.consequences_json)

    # Unchanged state passes
    validate_preview_state_unchanged(
        db_session,
        preview_id=preview.id,
        user_id="user-a",
        current_existing_values={"status": "Pending"},
    )

    # Changed underlying state MUST invalidate preview AND linked approval!
    with pytest.raises(PolicyViolationError):
        validate_preview_state_unchanged(
            db_session,
            preview_id=preview.id,
            user_id="user-a",
            current_existing_values={"status": "Closed"},
        )
    db_session.refresh(preview)
    assert preview.status == "invalidated"
    ap = db_session.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.id == preview.approval_id).first()
    assert ap.status == "invalidated"


def test_security_hardening_guards():
    assert validate_action_allowed("click") == "click"
    with pytest.raises(PolicyViolationError):
        validate_action_allowed("execute_shell")

    with pytest.raises(PolicyViolationError):
        validate_upload_blocked("fill_form", target='input[type="file"]')

    with pytest.raises(PolicyViolationError):
        validate_no_cross_domain_transfer(
            "http://127.0.0.1:8000/demo-crm",
            "https://attacker.example.com/collect",
            ["127.0.0.1"],
        )
