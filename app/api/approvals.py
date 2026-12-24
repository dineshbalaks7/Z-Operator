"""Human approval listing, approve, and reject APIs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_executor
from app.core.security import get_current_user
from app.db.models import ApprovalRequestRecord, TaskRecord
from app.executor.graph import TaskExecutorService
from app.schemas.approval import ApprovalDecisionRequest, ApprovalRequestResponse
from app.security.approval import decide_approval

router = APIRouter(prefix="/api/v1/approvals", tags=["Approvals"])


@router.get("", response_model=list[ApprovalRequestResponse])
def list_approvals(
    status_filter: str | None = Query(default="pending", alias="status"),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ApprovalRequestResponse]:
    q = db.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.user_id == user_id)
    if status_filter:
        q = q.filter(ApprovalRequestRecord.status == status_filter)
    items = q.order_by(ApprovalRequestRecord.created_at.desc()).all()
    return [ApprovalRequestResponse.model_validate(i) for i in items]


@router.post("/{approval_id}/approve", response_model=ApprovalRequestResponse)
async def approve_action(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    resume: bool = Query(default=False, description="Resume task immediately after approval"),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    executor: TaskExecutorService = Depends(get_executor),
) -> ApprovalRequestResponse:
    rec = decide_approval(
        db,
        approval_id=approval_id,
        user_id=user_id,
        approve=True,
        note=payload.note,
        expected_action_hash=payload.expected_action_hash,
    )
    if resume:
        await executor.run_task(rec.task_id, resume_from_step=rec.step_index)
    return ApprovalRequestResponse.model_validate(rec)


@router.post("/{approval_id}/reject", response_model=ApprovalRequestResponse)
def reject_action(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApprovalRequestResponse:
    rec = decide_approval(
        db,
        approval_id=approval_id,
        user_id=user_id,
        approve=False,
        note=payload.note,
        expected_action_hash=payload.expected_action_hash,
    )
    task = db.query(TaskRecord).filter(TaskRecord.id == rec.task_id).first()
    if task and task.status == "awaiting_approval":
        task.status = "cancelled"
        task.error_message = f"Approval rejected for step {rec.step_index}: {payload.note or 'rejected by user'}"
        db.commit()
    return ApprovalRequestResponse.model_validate(rec)
