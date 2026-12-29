"""Cost-to-Zero Compiler APIs: detect repeated prompts, compile skills, match Zero-AI triggers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.workflows import _to_workflow_response
from app.core.config import Settings, get_settings
from app.core.security import get_current_user
from app.schemas.workflow import WorkflowResponse
from app.workflows.compiler import (
    compile_task_to_skill,
    detect_repeated_prompts,
    enrich_workflow_compiler_info,
    get_compiler_summary,
    match_compiled_skill,
)

router = APIRouter(prefix="/api/v1/compiler", tags=["Cost-to-Zero Compiler"])


class CompileSkillRequest(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=160)
    upgrade_to_api: bool = True
    trigger_phrases: list[str] = Field(default_factory=list)


class MatchSkillRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class MatchSkillResponse(BaseModel):
    matched: bool
    workflow: WorkflowResponse | None = None
    mode: str | None = None
    savings_preview: dict[str, Any] | None = None


@router.get("/suggestions")
def list_compile_suggestions(
    min_repeats: int = Query(default=2, ge=2, le=50),
    limit: int = Query(default=10, ge=1, le=50),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[dict[str, Any]]:
    """Detect repeated verified Z-Ask prompts eligible for one-click Zero-AI compilation."""
    return detect_repeated_prompts(
        db,
        user_id=user_id,
        settings=settings,
        min_repeats=min_repeats,
        limit=limit,
    )


@router.get("/summary")
def get_summary(
    min_repeats: int = Query(default=2, ge=2, le=50),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Return workspace-wide Cost-to-Zero savings telemetry and compilation queue."""
    return get_compiler_summary(
        db,
        user_id=user_id,
        settings=settings,
        min_repeats=min_repeats,
    )


@router.post("/compile", response_model=WorkflowResponse, status_code=status.HTTP_201_CREATED)
def compile_skill(
    payload: CompileSkillRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WorkflowResponse:
    """Promote a verified task into an instant Zero-AI skill (upgrading to REST API when safe)."""
    wf, _ = compile_task_to_skill(
        db,
        task_id=payload.task_id,
        user_id=user_id,
        settings=settings,
        name=payload.name,
        upgrade_to_api=payload.upgrade_to_api,
        trigger_phrases=payload.trigger_phrases,
    )
    return _to_workflow_response(wf, db, settings)


@router.post("/match", response_model=MatchSkillResponse)
def match_skill(
    payload: MatchSkillRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MatchSkillResponse:
    """Deterministically match a Z-Ask message to a compiled Zero-AI skill (0 LLM tokens)."""
    wf = match_compiled_skill(db, user_id=user_id, message=payload.message)
    if wf is None:
        return MatchSkillResponse(matched=False)
    info = enrich_workflow_compiler_info(db, wf, settings)
    return MatchSkillResponse(
        matched=True,
        workflow=_to_workflow_response(wf, db, settings),
        mode=info["mode"],
        savings_preview=info,
    )
