"""Phase 2 APIs: Workflow Memory CRUD, versioning, param validation, promotion & Zero-AI replay."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_browser_manager, get_db, get_gateway
from app.api.tasks import _to_task_response
from app.browser.manager import BrowserSessionManager
from app.core.config import Settings, get_settings
from app.core.security import get_current_user
from app.db.models import LocatorProposalRecord, WorkflowRecord, WorkflowVersionRecord
from app.llm.gateway import LLMGateway
from app.schemas.task import TaskResponse
from app.schemas.workflow import (
    LocatorProposalResponse,
    WorkflowCreateRequest,
    WorkflowExecuteRequest,
    WorkflowResponse,
    WorkflowUpdateRequest,
    WorkflowValidateParamsRequest,
    WorkflowVersionResponse,
)
from app.workflows.replay import WorkflowReplayService
from app.workflows.service import (
    create_workflow,
    delete_workflow,
    duplicate_workflow,
    get_owned_workflow,
    promote_locator_proposal,
    promote_verified_task_to_workflow,
    update_workflow,
    validate_and_substitute_params,
)

router = APIRouter(prefix="/api/v1/workflows", tags=["Workflows (Phase 2)"])


@router.post("", response_model=WorkflowResponse, status_code=status.HTTP_201_CREATED)
def create_wf(
    payload: WorkflowCreateRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowResponse:
    return WorkflowResponse.model_validate(create_workflow(db, user_id=user_id, payload=payload))


@router.get("", response_model=list[WorkflowResponse])
def list_wfs(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WorkflowResponse]:
    items = (
        db.query(WorkflowRecord)
        .filter(WorkflowRecord.user_id == user_id)
        .order_by(WorkflowRecord.updated_at.desc())
        .all()
    )
    return [WorkflowResponse.model_validate(i) for i in items]


@router.get("/{workflow_id}", response_model=WorkflowResponse)
def get_wf(
    workflow_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowResponse:
    return WorkflowResponse.model_validate(get_owned_workflow(db, workflow_id, user_id))


@router.put("/{workflow_id}", response_model=WorkflowResponse)
def update_wf(
    workflow_id: str,
    payload: WorkflowUpdateRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowResponse:
    return WorkflowResponse.model_validate(
        update_workflow(db, workflow_id=workflow_id, user_id=user_id, payload=payload)
    )


@router.post("/{workflow_id}/duplicate", response_model=WorkflowResponse, status_code=status.HTTP_201_CREATED)
def duplicate_wf(
    workflow_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowResponse:
    return WorkflowResponse.model_validate(
        duplicate_workflow(db, workflow_id=workflow_id, user_id=user_id)
    )


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_wf(
    workflow_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    delete_workflow(db, workflow_id=workflow_id, user_id=user_id)


@router.get("/{workflow_id}/versions", response_model=list[WorkflowVersionResponse])
def list_wf_versions(
    workflow_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WorkflowVersionResponse]:
    get_owned_workflow(db, workflow_id, user_id)
    versions = (
        db.query(WorkflowVersionRecord)
        .filter(WorkflowVersionRecord.workflow_id == workflow_id)
        .order_by(WorkflowVersionRecord.version.desc())
        .all()
    )
    return [WorkflowVersionResponse.model_validate(v) for v in versions]


@router.post("/{workflow_id}/validate-params")
def validate_wf_params(
    workflow_id: str,
    payload: WorkflowValidateParamsRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    wf = get_owned_workflow(db, workflow_id, user_id)
    resolved, actions = validate_and_substitute_params(wf, payload.params)
    return {"valid": True, "resolved_params": resolved, "action_count": len(actions)}


@router.post("/from-task/{task_id}", response_model=WorkflowResponse, status_code=status.HTTP_201_CREATED)
def promote_task(
    task_id: str,
    name: str = Query(..., min_length=2, max_length=160),
    description: str = Query(default=""),
    parameterize_inputs: bool = Query(default=False),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowResponse:
    wf = promote_verified_task_to_workflow(
        db, task_id=task_id, user_id=user_id, name=name, description=description, parameterize_inputs=parameterize_inputs
    )
    return WorkflowResponse.model_validate(wf)


@router.post("/{workflow_id}/execute", response_model=TaskResponse)
async def execute_wf(
    workflow_id: str,
    payload: WorkflowExecuteRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
    gateway: LLMGateway = Depends(get_gateway),
    settings: Settings = Depends(get_settings),
) -> TaskResponse:
    service = WorkflowReplayService(
        settings=settings, browser_manager=browser_manager, gateway=gateway
    )
    task = await service.execute_workflow(
        db,
        workflow_id=workflow_id,
        user_id=user_id,
        params=payload.params,
        browser_session_id=payload.browser_session_id,
        allow_self_healing=payload.allow_self_healing,
        redact_screenshots=payload.redact_screenshots,
        prepare_only=payload.prepare_only,
    )
    return _to_task_response(task, db, settings)


@router.get("/{workflow_id}/proposals", response_model=list[LocatorProposalResponse])
def list_proposals(
    workflow_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[LocatorProposalResponse]:
    get_owned_workflow(db, workflow_id, user_id)
    props = (
        db.query(LocatorProposalRecord)
        .filter(LocatorProposalRecord.workflow_id == workflow_id)
        .order_by(LocatorProposalRecord.created_at.desc())
        .all()
    )
    return [LocatorProposalResponse.model_validate(p) for p in props]


@router.post("/proposals/{proposal_id}/promote", response_model=LocatorProposalResponse)
def promote_proposal(
    proposal_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LocatorProposalResponse:
    return LocatorProposalResponse.model_validate(
        promote_locator_proposal(db, proposal_id=proposal_id, user_id=user_id)
    )
