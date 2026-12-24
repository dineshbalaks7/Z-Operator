"""Phase 2 APIs: Deterministic Change Previews & state-hash validation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.core.exceptions import AuthorizationError, NotFoundError
from app.core.security import get_current_user
from app.db.models import ChangePreviewRecord
from app.schemas.workflow import ChangePreviewCreateRequest, ChangePreviewResponse
from app.security.preview import create_change_preview, validate_preview_state_unchanged

router = APIRouter(prefix="/api/v1/previews", tags=["Change Previews (Phase 2)"])


@router.post("", response_model=ChangePreviewResponse, status_code=status.HTTP_201_CREATED)
def create_preview(
    payload: ChangePreviewCreateRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ChangePreviewResponse:
    rec = create_change_preview(
        db,
        user_id=user_id,
        task_id=payload.task_id,
        step_index=payload.step_index,
        action_type=payload.action_type,
        target_url=payload.target_url,
        target_selector=payload.target_selector,
        target_record=payload.target_record,
        existing_values=payload.existing_values,
        proposed_values=payload.proposed_values,
        description=payload.description,
        request_approval=payload.request_approval,
        approval_ttl_seconds=settings.approval_ttl_seconds,
    )
    return ChangePreviewResponse.model_validate(rec)


@router.get("", response_model=list[ChangePreviewResponse])
def list_previews(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ChangePreviewResponse]:
    items = (
        db.query(ChangePreviewRecord)
        .filter(ChangePreviewRecord.user_id == user_id)
        .order_by(ChangePreviewRecord.created_at.desc())
        .all()
    )
    return [ChangePreviewResponse.model_validate(i) for i in items]


@router.get("/{preview_id}", response_model=ChangePreviewResponse)
def get_preview(
    preview_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChangePreviewResponse:
    rec = db.query(ChangePreviewRecord).filter(ChangePreviewRecord.id == preview_id).first()
    if not rec:
        raise NotFoundError(f"Change preview '{preview_id}' not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("Access denied for this change preview.")
    return ChangePreviewResponse.model_validate(rec)


@router.post("/{preview_id}/validate-state", response_model=ChangePreviewResponse)
def validate_preview_state(
    preview_id: str,
    current_existing_values: dict[str, Any],
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChangePreviewResponse:
    rec = validate_preview_state_unchanged(
        db,
        preview_id=preview_id,
        user_id=user_id,
        current_existing_values=current_existing_values,
    )
    return ChangePreviewResponse.model_validate(rec)
