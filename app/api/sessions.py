"""Browser session management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_browser_manager, get_db
from app.browser.manager import BrowserSessionManager
from app.core.exceptions import AuthorizationError, NotFoundError
from app.core.security import get_current_user
from app.db.models import BrowserSessionRecord
from app.schemas.session import (
    BrowserSessionCapacityResponse,
    BrowserSessionCreate,
    BrowserSessionResponse,
)

router = APIRouter(prefix="/api/v1/sessions", tags=["Browser Sessions"])


def _to_session_response(
    record: BrowserSessionRecord,
    browser_manager: BrowserSessionManager,
) -> BrowserSessionResponse:
    is_live = False
    if record.status == "closed":
        runtime_state = "closed"
    else:
        is_live = browser_manager.is_live(record.id, record.user_id)
        runtime_state = "live" if is_live else "stale"
    return BrowserSessionResponse.model_validate(record).model_copy(
        update={"is_live": is_live, "runtime_state": runtime_state}
    )


@router.post("", response_model=BrowserSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    payload: BrowserSessionCreate,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
) -> BrowserSessionResponse:
    record = BrowserSessionRecord(
        user_id=user_id,
        name=payload.name,
        headless=payload.headless,
        persistent=payload.persistent,
        status="active",
    )
    db.add(record)
    db.commit()
    db.refresh(record)

    try:
        await browser_manager.create_or_get_session(
            session_id=record.id,
            user_id=user_id,
            headless=payload.headless,
            persistent=payload.persistent,
        )
    except Exception:
        record.status = "closed"
        db.commit()
        raise
    return _to_session_response(record, browser_manager)


@router.get("/capacity", response_model=BrowserSessionCapacityResponse)
def get_session_capacity(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
) -> BrowserSessionCapacityResponse:
    records = (
        db.query(BrowserSessionRecord.id, BrowserSessionRecord.user_id, BrowserSessionRecord.status)
        .filter(BrowserSessionRecord.user_id == user_id)
        .all()
    )
    persisted_active_count = 0
    stale_active_count = 0
    closed_count = 0
    for rec_id, rec_user_id, rec_status in records:
        if rec_status == "closed":
            closed_count += 1
        else:
            persisted_active_count += 1
            if not browser_manager.is_live(rec_id, rec_user_id):
                stale_active_count += 1

    snap = browser_manager.capacity_snapshot(user_id)
    return BrowserSessionCapacityResponse(
        **snap,
        persisted_active_count=persisted_active_count,
        stale_active_count=stale_active_count,
        closed_count=closed_count,
        total_persisted_count=len(records),
    )


@router.get("", response_model=list[BrowserSessionResponse])
def list_sessions(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
) -> list[BrowserSessionResponse]:
    records = (
        db.query(BrowserSessionRecord)
        .filter(BrowserSessionRecord.user_id == user_id)
        .order_by(BrowserSessionRecord.created_at.desc())
        .all()
    )
    return [_to_session_response(r, browser_manager) for r in records]


@router.delete("/{session_id}", response_model=BrowserSessionResponse)
async def close_session(
    session_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
) -> BrowserSessionResponse:
    record = db.query(BrowserSessionRecord).filter(BrowserSessionRecord.id == session_id).first()
    if not record:
        raise NotFoundError(f"Browser session '{session_id}' not found.")
    if record.user_id != user_id:
        raise AuthorizationError("Access denied for this browser session.")

    await browser_manager.close_session(session_id)
    record.status = "closed"
    db.commit()
    db.refresh(record)
    return _to_session_response(record, browser_manager)
