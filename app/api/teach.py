"""Phase 2 APIs: Teach Mode recording lifecycle (start, event, pause, resume, stop, review, save)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.security import get_current_user
from app.db.models import TeachRecordingRecord
from app.schemas.workflow import (
    TeachRecordEventRequest,
    TeachRecordingResponse,
    TeachSaveWorkflowRequest,
    TeachStartRequest,
    WorkflowResponse,
)
from app.workflows.teach import (
    append_recorded_event,
    get_owned_recording,
    save_recording_as_workflow,
    set_recording_status,
    start_recording,
)

router = APIRouter(prefix="/api/v1/teach", tags=["Teach Mode (Phase 2)"])


@router.post("/recordings", response_model=TeachRecordingResponse, status_code=status.HTTP_201_CREATED)
def start_teach_recording(
    payload: TeachStartRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TeachRecordingResponse:
    rec = start_recording(
        db,
        user_id=user_id,
        name=payload.name,
        start_url=payload.start_url,
        browser_session_id=payload.browser_session_id,
    )
    return TeachRecordingResponse.model_validate(rec)


@router.get("/recordings", response_model=list[TeachRecordingResponse])
def list_recordings(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TeachRecordingResponse]:
    items = (
        db.query(TeachRecordingRecord)
        .filter(TeachRecordingRecord.user_id == user_id)
        .order_by(TeachRecordingRecord.created_at.desc())
        .all()
    )
    return [TeachRecordingResponse.model_validate(i) for i in items]


@router.get("/recordings/{recording_id}", response_model=TeachRecordingResponse)
def review_recording(
    recording_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TeachRecordingResponse:
    return TeachRecordingResponse.model_validate(get_owned_recording(db, recording_id, user_id))


@router.post("/recordings/{recording_id}/events", response_model=TeachRecordingResponse)
def record_event(
    recording_id: str,
    payload: TeachRecordEventRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TeachRecordingResponse:
    rec = append_recorded_event(db, recording_id=recording_id, user_id=user_id, event=payload)
    return TeachRecordingResponse.model_validate(rec)


@router.post("/recordings/{recording_id}/pause", response_model=TeachRecordingResponse)
def pause_recording(
    recording_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TeachRecordingResponse:
    return TeachRecordingResponse.model_validate(
        set_recording_status(db, recording_id=recording_id, user_id=user_id, new_status="paused")
    )


@router.post("/recordings/{recording_id}/resume", response_model=TeachRecordingResponse)
def resume_recording(
    recording_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TeachRecordingResponse:
    return TeachRecordingResponse.model_validate(
        set_recording_status(db, recording_id=recording_id, user_id=user_id, new_status="recording")
    )


@router.post("/recordings/{recording_id}/stop", response_model=TeachRecordingResponse)
def stop_recording(
    recording_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TeachRecordingResponse:
    return TeachRecordingResponse.model_validate(
        set_recording_status(db, recording_id=recording_id, user_id=user_id, new_status="stopped")
    )


@router.post("/recordings/{recording_id}/save", response_model=WorkflowResponse, status_code=status.HTTP_201_CREATED)
def save_recording(
    recording_id: str,
    payload: TeachSaveWorkflowRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowResponse:
    _, wf = save_recording_as_workflow(
        db,
        recording_id=recording_id,
        user_id=user_id,
        name=payload.name,
        description=payload.description,
        parameterize_inputs=payload.parameterize_inputs,
        postconditions=payload.postconditions,
    )
    return WorkflowResponse.model_validate(wf)
