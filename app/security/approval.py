"""Deterministic risk classification policy and SHA-256 bound human approvals."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError
from app.core.security import canonical_hash
from app.db.models import ApprovalRequestRecord
from app.schemas.plan import ActionStep, ActionType, RiskLevel

_HIGH_RISK_ACTIONS = {
    ActionType.SUBMIT,
    ActionType.DELETE,
    ActionType.SEND_COMMUNICATION,
}

_SENSITIVE_TARGET_RE = re.compile(
    r"\b(delete|remove|erase|send|email|notify|submit|approve|reject|transfer|pay|checkout|password|credential|role|permission|confirm)\b",
    re.IGNORECASE,
)

_READ_ONLY_ACTIONS = {
    ActionType.NAVIGATE,
    ActionType.SCROLL,
    ActionType.SWITCH_TAB,
    ActionType.NEW_TAB,
    ActionType.CLOSE_TAB,
    ActionType.SCREENSHOT,
    ActionType.EXTRACT_TABLE,
    ActionType.PAGINATE_AND_EXTRACT,
    ActionType.WAIT,
    ActionType.VERIFY_TEXT,
    ActionType.EXPORT_EXCEL,
}


def classify_action_risk(step: ActionStep) -> tuple[RiskLevel, bool, str]:
    """Deterministically classify an action's risk level and whether approval is required."""
    if step.action_type in _HIGH_RISK_ACTIONS:
        return (
            RiskLevel.HIGH,
            True,
            f"Action '{step.action_type.value}' performs an external communication, submission, or deletion.",
        )

    combined_text = f"{step.description} {step.target or ''} {step.parameters}"
    if step.action_type == ActionType.CLICK and _SENSITIVE_TARGET_RE.search(combined_text):
        return (
            RiskLevel.HIGH,
            True,
            f"Click target appears to trigger a sensitive or state-changing action: '{step.description or step.target}'.",
        )

    if step.action_type in {ActionType.FILL_FORM, ActionType.TYPE}:
        if any(
            k in str(step.target or "").lower()
            for k in ("password", "secret", "card", "ssn", "token", "api_key")
        ):
            return (
                RiskLevel.HIGH,
                True,
                "Typing into a sensitive credential or secret field requires explicit approval.",
            )
        return (RiskLevel.MEDIUM, False, "Form input before submission.")

    if step.action_type == ActionType.SELECT_OPTION:
        return (RiskLevel.LOW, False, "Read-only filter/dropdown selection.")

    if step.action_type in _READ_ONLY_ACTIONS:
        return (RiskLevel.LOW, False, "Authorised read-only operation.")

    return (RiskLevel.MEDIUM, False, "Standard browser interaction.")


def compute_action_hash(step: ActionStep) -> str:
    """Compute exact canonical SHA-256 hash binding approval to action type, target, value, and params."""
    payload = {
        "step_index": step.step_index,
        "action_type": step.action_type.value,
        "target": step.target,
        "value": step.value,
        "parameters": step.parameters,
    }
    return canonical_hash(payload)


def create_approval_request(
    db: Session,
    *,
    task_id: str,
    user_id: str,
    step: ActionStep,
    risk_level: RiskLevel,
    reason: str,
    ttl_seconds: int = 600,
    suppress_notification: bool = False,
) -> ApprovalRequestRecord:
    proposed = step.model_dump(mode="json")
    action_hash = compute_action_hash(step)
    record = ApprovalRequestRecord(
        task_id=task_id,
        user_id=user_id,
        step_index=step.step_index,
        action_type=step.action_type.value,
        risk_level=risk_level.value,
        reason=reason,
        proposed_action_json=proposed,
        action_hash=action_hash,
        status="pending",
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds),
    )
    record._suppress_notification = suppress_notification
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def verify_approved_action(
    db: Session,
    *,
    task_id: str,
    step: ActionStep,
) -> ApprovalRequestRecord | None:
    """Return a valid approved record bound to this exact action hash, or None."""
    current_hash = compute_action_hash(step)
    records = (
        db.query(ApprovalRequestRecord)
        .filter(
            ApprovalRequestRecord.task_id == task_id,
            ApprovalRequestRecord.step_index == step.step_index,
        )
        .order_by(ApprovalRequestRecord.created_at.desc())
        .all()
    )
    for rec in records:
        if rec.status == "approved":
            expires_at = rec.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= datetime.now(timezone.utc):
                rec.status = "expired"
                db.commit()
                continue
            if rec.action_hash != current_hash:
                # Invalidate approval if the proposed action mutated!
                rec.status = "invalidated"
                rec.decision_note = (
                    (rec.decision_note or "")
                    + " [Auto-invalidated: proposed action parameters changed]"
                ).strip()
                db.commit()
                return None
            return rec
    return None


def decide_approval(
    db: Session,
    *,
    approval_id: str,
    user_id: str,
    approve: bool,
    note: str | None = None,
    expected_action_hash: str | None = None,
) -> ApprovalRequestRecord:
    rec = (
        db.query(ApprovalRequestRecord)
        .filter(ApprovalRequestRecord.id == approval_id)
        .first()
    )
    if not rec:
        raise NotFoundError(f"Approval request '{approval_id}' not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("You do not have permission to decide this approval request.")
    if rec.status != "pending":
        raise PolicyViolationError(f"Approval request is already '{rec.status}' and cannot be modified.")

    expires_at = rec.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        rec.status = "expired"
        db.commit()
        raise PolicyViolationError("Approval request has expired.")

    if expected_action_hash and expected_action_hash != rec.action_hash:
        rec.status = "invalidated"
        rec.decision_note = "Invalidated due to action_hash mismatch during decision."
        db.commit()
        raise PolicyViolationError(
            "Proposed action has changed (action_hash mismatch). Approval invalidated."
        )

    rec.status = "approved" if approve else "rejected"
    rec.decided_by = user_id
    rec.decision_note = note
    rec.decided_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(rec)
    return rec
