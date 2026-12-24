"""Browser session management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_browser_manager, get_db
from app.browser.manager import BrowserSessionManager
from app.core.exceptions import AuthorizationError, NotFoundError
from app.core.security import get_current_user
from app.db.models import BrowserSessionRecord
from app.schemas.session import BrowserSessionCreate, BrowserSessionResponse

router = APIRouter(prefix="/api/v1/sessions", tags=["Browser Sessions"])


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

    await browser_manager.create_or_get_session(
        session_id=record.id,
        user_id=user_id,
        headless=payload.headless,
        persistent=payload.persistent,
    )
    return BrowserSessionResponse.model_validate(record)


@router.get("", response_model=list[BrowserSessionResponse])
def list_sessions(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[BrowserSessionResponse]:
    records = (
        db.query(BrowserSessionRecord)
        .filter(BrowserSessionRecord.user_id == user_id)
        .order_by(BrowserSessionRecord.created_at.desc())
        .all()
    )
    return [BrowserSessionResponse.model_validate(r) for r in records]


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
    return BrowserSessionResponse.model_validate(record)
