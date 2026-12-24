"""Phase 2 APIs: Historical Evidence Replay, Manual Takeover, Checkpoint Resume & Recovery Stats."""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_browser_manager, get_db, get_executor
from app.browser.manager import BrowserSessionManager
from app.core.exceptions import AuthorizationError, NotFoundError
from app.core.security import get_current_user
from app.db.models import (
    EvidenceTimelineRecord,
    LocatorProposalRecord,
    RecoveryAttemptRecord,
    TaskRecord,
)
from app.executor.checkpoints import prepare_safe_resume
from app.executor.graph import TaskExecutorService
from app.executor.takeover import pause_for_takeover, resume_from_takeover
from app.schemas.workflow import (
    EvidenceTimelineEntryResponse,
    ExecutionReplayResponse,
    RecoveryAttemptResponse,
    RecoveryStatsResponse,
    TakeoverPauseRequest,
    TakeoverResponse,
    TakeoverResumeRequest,
)

router = APIRouter(prefix="/api/v1", tags=["Evidence, Takeover & Recovery (Phase 2)"])


def _require_task_owner(db: Session, task_id: str, user_id: str) -> TaskRecord:
    task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
    if not task:
        raise NotFoundError(f"Task '{task_id}' not found.")
    if task.user_id != user_id:
        raise AuthorizationError("Access denied for this task.")
    return task


@router.get("/evidence/{task_id}/replay", response_model=ExecutionReplayResponse)
def replay_task_evidence(
    task_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionReplayResponse:
    """Chronological HISTORICAL replay (never re-executes browser actions)."""
    task = _require_task_owner(db, task_id, user_id)
    events = (
        db.query(EvidenceTimelineRecord)
        .filter(EvidenceTimelineRecord.task_id == task_id)
        .order_by(EvidenceTimelineRecord.created_at.asc(), EvidenceTimelineRecord.step_index.asc())
        .all()
    )
    timeline = [
        EvidenceTimelineEntryResponse(
            id=e.id,
            task_id=e.task_id,
            step_index=e.step_index,
            event_type=e.event_type,
            source_url=e.source_url,
            action_performed=e.action_performed,
            before_screenshot_id=e.before_screenshot_id,
            after_screenshot_id=e.after_screenshot_id,
            before_screenshot_url=(
                f"/api/v1/results/{task_id}/screenshots/{e.before_screenshot_id}"
                if e.before_screenshot_id
                else None
            ),
            after_screenshot_url=(
                f"/api/v1/results/{task_id}/screenshots/{e.after_screenshot_id}"
                if e.after_screenshot_id
                else None
            ),
            verification_json=e.verification_json,
            extraction_ref_id=e.extraction_ref_id,
            recovery_attempt_id=e.recovery_attempt_id,
            approval_id=e.approval_id,
            details_json=e.details_json or {},
            created_at=e.created_at,
        )
        for e in events
    ]
    return ExecutionReplayResponse(
        task_id=task.id,
        mode="historical_replay",
        re_executed=False,
        status=task.status,
        timeline=timeline,
    )


@router.post("/tasks/{task_id}/takeover/pause", response_model=TakeoverResponse)
async def takeover_pause(
    task_id: str,
    payload: TakeoverPauseRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
) -> TakeoverResponse:
    rec = await pause_for_takeover(
        db,
        task_id=task_id,
        user_id=user_id,
        reason=payload.reason,
        browser_manager=browser_manager,
    )
    return TakeoverResponse.model_validate(rec)


@router.post("/tasks/{task_id}/takeover/resume", response_model=TakeoverResponse)
async def takeover_resume(
    task_id: str,
    payload: TakeoverResumeRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
) -> TakeoverResponse:
    rec = await resume_from_takeover(
        db,
        task_id=task_id,
        user_id=user_id,
        browser_manager=browser_manager,
        notes=payload.notes,
        expected_url_contains=payload.expected_url_contains,
    )
    return TakeoverResponse.model_validate(rec)


@router.post("/tasks/{task_id}/checkpoint/resume")
async def resume_from_checkpoint(
    task_id: str,
    execute: bool = False,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    executor: TaskExecutorService = Depends(get_executor),
) -> dict:
    plan = prepare_safe_resume(db, task_id=task_id, user_id=user_id)
    if execute:
        await executor.run_task(task_id, resume_from_step=plan["resume_from_step"])
    return plan


@router.get("/recovery/stats", response_model=RecoveryStatsResponse)
def get_recovery_stats(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RecoveryStatsResponse:
    attempts = (
        db.query(RecoveryAttemptRecord)
        .filter(RecoveryAttemptRecord.user_id == user_id)
        .all()
    )
    promoted = (
        db.query(LocatorProposalRecord)
        .filter(LocatorProposalRecord.status == "promoted")
        .count()
    )
    by_layer = dict(Counter(a.layer_used for a in attempts))
    return RecoveryStatsResponse(
        total_attempts=len(attempts),
        succeeded=sum(1 for a in attempts if a.outcome == "recovered"),
        failed=sum(1 for a in attempts if a.outcome == "failed"),
        ambiguous_blocked=sum(1 for a in attempts if a.outcome == "ambiguous"),
        llm_assisted=sum(1 for a in attempts if a.used_llm),
        deterministic_recovered=sum(
            1 for a in attempts if a.outcome == "recovered" and not a.used_llm
        ),
        by_layer=by_layer,
        promoted_proposals=promoted,
    )


@router.get("/recovery/attempts", response_model=list[RecoveryAttemptResponse])
def list_recovery_attempts(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RecoveryAttemptResponse]:
    items = (
        db.query(RecoveryAttemptRecord)
        .filter(RecoveryAttemptRecord.user_id == user_id)
        .order_by(RecoveryAttemptRecord.created_at.desc())
        .limit(100)
        .all()
    )
    return [RecoveryAttemptResponse.model_validate(i) for i in items]
