"""Module 8: Verified Checkpoint Persistence & Safe Resume (no duplicate side effects)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError
from app.db.models import ApprovalRequestRecord, ExecutionCheckpointRecord, TaskRecord


def save_checkpoint(
    db: Session,
    *,
    task_id: str,
    user_id: str,
    step_index: int,
    node: str,
    page_url: str | None = None,
    dom_hash: str | None = None,
    side_effect_status: str = "none",
    idempotency_key: str | None = None,
    state_json: dict[str, Any] | None = None,
    verified: bool = True,
) -> ExecutionCheckpointRecord:
    cp = ExecutionCheckpointRecord(
        task_id=task_id,
        user_id=user_id,
        step_index=step_index,
        node=node,
        page_url=page_url,
        dom_hash=dom_hash,
        side_effect_status=side_effect_status,
        idempotency_key=idempotency_key,
        state_json=state_json or {},
        verified=verified,
    )
    db.add(cp)
    db.commit()
    db.refresh(cp)
    return cp


def prepare_safe_resume(
    db: Session,
    *,
    task_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Validate checkpoints & approvals before resuming. Never repeat uncertain external modifications."""
    task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
    if not task:
        raise NotFoundError(f"Task '{task_id}' not found.")
    if task.user_id != user_id:
        raise AuthorizationError("Access denied for this task.")
    if task.status in {"completed", "cancelled"}:
        raise PolicyViolationError(f"Task is already in terminal state '{task.status}'.")
    if task.status == 'unconfirmed' or (task.plan_json or {}).get('deterministic_only'):
        raise PolicyViolationError('Unconfirmed or productivity tasks require evidence review through their owning batch or schedule.')

    checkpoints = (
        db.query(ExecutionCheckpointRecord)
        .filter(ExecutionCheckpointRecord.task_id == task_id)
        .order_by(ExecutionCheckpointRecord.step_index.desc(), ExecutionCheckpointRecord.created_at.desc())
        .all()
    )

    # Block automatic retry if any external modification has uncertain completion!
    for cp in checkpoints:
        if cp.side_effect_status == "uncertain":
            raise PolicyViolationError(
                f"Step {cp.step_index} has an uncertain external modification. "
                "Automatic retry blocked to prevent duplicate side effects; manual review required.",
                details={"step_index": cp.step_index, "checkpoint_id": cp.id},
            )

    # Revalidate pending approvals
    pending_approval = (
        db.query(ApprovalRequestRecord)
        .filter(
            ApprovalRequestRecord.task_id == task_id,
            ApprovalRequestRecord.status == "pending",
        )
        .first()
    )
    if pending_approval:
        raise PolicyViolationError(
            f"Task has pending approval '{pending_approval.id}' for step {pending_approval.step_index}. "
            "Approve or reject it before resuming.",
            details={"approval_id": pending_approval.id},
        )

    last_verified = next((cp for cp in checkpoints if cp.verified), None)
    resume_step = (last_verified.step_index + 1) if last_verified else 0

    completed_keys = [
        cp.idempotency_key
        for cp in checkpoints
        if cp.verified and cp.side_effect_status == "completed" and cp.idempotency_key
    ]

    return {
        "task_id": task.id,
        "resume_from_step": resume_step,
        "last_verified_step": last_verified.step_index if last_verified else None,
        "last_page_url": last_verified.page_url if last_verified else None,
        "completed_side_effect_keys": completed_keys,
    }
