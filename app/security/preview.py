"""Deterministic Change Preview service with state-hash binding and approval invalidation."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError
from app.core.security import canonical_hash, redact_obj
from app.db.models import ApprovalRequestRecord, ChangePreviewRecord
from app.schemas.plan import ActionStep, ActionType, RiskLevel
from app.security.approval import classify_action_risk, compute_action_hash, create_approval_request

_STATE_MODIFYING_ACTIONS = {
    ActionType.SUBMIT,
    ActionType.DELETE,
    ActionType.SEND_COMMUNICATION,
    ActionType.FILL_FORM,
}


def compute_state_hash(existing_values: dict[str, Any], target_page: str, target_record: str | None) -> str:
    return canonical_hash(
        {
            "target_page": target_page,
            "target_record": target_record,
            "existing_values": existing_values,
        }
    )


def _derive_consequences(
    action_type: ActionType,
    target_record: str | None,
    existing_values: dict[str, Any],
    proposed_values: dict[str, Any],
) -> tuple[list[str], bool]:
    """Deterministically list known consequences. Flag manual_review if unpredictable."""
    consequences: list[str] = []
    manual_review = False

    rec_label = target_record or "unspecified record"
    if action_type == ActionType.DELETE:
        consequences.append(f"Permanently removes or archives {rec_label}.")
        consequences.append("Action may be irreversible without database backup.")
        manual_review = True
    elif action_type == ActionType.SEND_COMMUNICATION:
        consequences.append(f"Sends external communication related to {rec_label}.")
        consequences.append("Delivered messages cannot be unsent.")
        manual_review = True
    elif action_type == ActionType.SUBMIT:
        changed = [
            f"{k}: '{existing_values.get(k, '<empty>')}' -> '{v}'"
            for k, v in proposed_values.items()
        ]
        if changed:
            consequences.append(f"Modifies {rec_label}: " + "; ".join(changed[:8]))
        else:
            consequences.append(f"Submits a form affecting {rec_label}; exact downstream changes could not be fully predicted.")
            manual_review = True
    else:
        consequences.append(f"Updates local form state for {rec_label} before submission.")
        if not proposed_values:
            manual_review = True

    return consequences, manual_review


def create_change_preview(
    db: Session,
    *,
    user_id: str,
    task_id: str | None,
    step_index: int,
    action_type: ActionType,
    target_url: str,
    target_selector: str | None = None,
    target_record: str | None = None,
    existing_values: dict[str, Any] | None = None,
    proposed_values: dict[str, Any] | None = None,
    description: str = "",
    request_approval: bool = True,
    approval_ttl_seconds: int = 600,
) -> ChangePreviewRecord:
    existing = redact_obj(existing_values or {})
    proposed = redact_obj(proposed_values or {})
    parsed = urlparse(target_url)
    target_app = parsed.hostname or target_url

    step = ActionStep(
        step_index=step_index,
        action_type=action_type,
        description=description or f"{action_type.value} on {target_record or target_url}",
        target=target_selector or target_url,
        value=proposed or None,
        parameters={"target_record": target_record, "target_url": target_url},
    )
    risk_level, needs_approval, reason = classify_action_risk(step)
    if action_type in _STATE_MODIFYING_ACTIONS and risk_level == RiskLevel.LOW:
        risk_level = RiskLevel.MEDIUM

    consequences, manual_review = _derive_consequences(
        action_type, target_record, existing, proposed
    )
    action_hash = compute_action_hash(step)
    state_hash = compute_state_hash(existing, target_url, target_record)

    approval_id: str | None = None
    if request_approval and task_id and (needs_approval or risk_level == RiskLevel.HIGH or manual_review):
        approval = create_approval_request(
            db,
            task_id=task_id,
            user_id=user_id,
            step=step,
            risk_level=risk_level,
            reason=f"{reason} Preview state_hash={state_hash[:12]}",
            ttl_seconds=approval_ttl_seconds,
        )
        approval_id = approval.id

    rec = ChangePreviewRecord(
        task_id=task_id,
        user_id=user_id,
        step_index=step_index,
        target_application=target_app,
        target_page=target_url,
        proposed_operation=action_type.value,
        target_record=target_record,
        existing_values_json=existing,
        proposed_values_json=proposed,
        risk_level=risk_level.value,
        consequences_json=consequences,
        manual_review_required=manual_review,
        action_hash=action_hash,
        state_hash=state_hash,
        status="pending",
        approval_id=approval_id,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def validate_preview_state_unchanged(
    db: Session,
    *,
    preview_id: str,
    user_id: str,
    current_existing_values: dict[str, Any],
) -> ChangePreviewRecord:
    """Invalidate preview and any linked approval if underlying state changed."""
    preview = db.query(ChangePreviewRecord).filter(ChangePreviewRecord.id == preview_id).first()
    if not preview:
        raise NotFoundError(f"Change preview '{preview_id}' not found.")
    if preview.user_id != user_id:
        raise AuthorizationError("Access denied for this change preview.")

    current_hash = compute_state_hash(
        redact_obj(current_existing_values),
        preview.target_page,
        preview.target_record,
    )
    if current_hash != preview.state_hash:
        preview.status = "invalidated"
        if preview.approval_id:
            approval = db.query(ApprovalRequestRecord).filter(
                ApprovalRequestRecord.id == preview.approval_id
            ).first()
            if approval and approval.status in {"pending", "approved"}:
                approval.status = "invalidated"
                approval.decision_note = (
                    (approval.decision_note or "")
                    + " [Auto-invalidated: underlying record state changed]"
                ).strip()
        db.commit()
        raise PolicyViolationError(
            "Underlying record state changed since preview was generated. Approval invalidated.",
            details={"preview_id": preview.id},
        )
    return preview
