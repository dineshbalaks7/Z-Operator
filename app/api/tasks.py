"""Task lifecycle, history, execution review, cancellation, and SSE streaming APIs."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_executor
from app.core.config import Settings, get_settings
from app.core.events import event_bus
from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError
from app.core.security import get_current_user, get_raw_api_key
from app.db.models import (
    ActionLogRecord,
    ApprovalRequestRecord,
    ExtractionResultRecord,
    LLMUsageLogRecord,
    ScreenshotEvidenceRecord,
    TaskRecord,
)
from app.executor.graph import TaskExecutorService
from app.schemas.approval import ApprovalRequestResponse
from app.schemas.extraction import ExtractionResultResponse, ScreenshotEvidenceResponse
from app.schemas.llm import LLMUsageLogResponse, LLMUsageSummary
from app.schemas.task import (
    ActionLogResponse,
    TaskCreateRequest,
    TaskResponse,
    TaskReviewResponse,
)

router = APIRouter(prefix="/api/v1/tasks", tags=["Tasks"])


def _to_task_response(task: TaskRecord, db: Session, settings: Settings) -> TaskResponse:
    latest_excel = (
        db.query(ExtractionResultRecord)
        .filter(
            ExtractionResultRecord.task_id == task.id,
            ExtractionResultRecord.excel_file_path.isnot(None),
        )
        .order_by(ExtractionResultRecord.extracted_at.desc())
        .first()
    )
    excel_url = f"/api/v1/results/{task.id}/excel" if latest_excel else None
    return TaskResponse(
        id=task.id,
        user_id=task.user_id,
        browser_session_id=task.browser_session_id,
        instruction=task.instruction,
        target_url=task.target_url,
        status=task.status,
        current_node=task.current_node,
        intent_json=task.intent_json,
        plan_json=task.plan_json,
        verification_json=task.verification_json,
        clarification_question=task.clarification_question,
        error_message=task.error_message,
        llm_usage=LLMUsageSummary(
            calls_used=task.llm_calls_used or 0,
            max_calls=task.max_llm_calls,
            tokens_used=task.llm_tokens_used or 0,
            max_tokens=task.max_total_tokens,
            cache_hits=task.cache_hits or 0,
            provider=settings.llm_provider,
            model=settings.llm_model,
        ),
        excel_download_url=excel_url,
        created_at=task.created_at,
        started_at=task.started_at,
        completed_at=task.completed_at,
        updated_at=task.updated_at,
    )


def _get_owned_task(db: Session, task_id: str, user_id: str) -> TaskRecord:
    task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
    if not task:
        raise NotFoundError(f"Task '{task_id}' not found.")
    if task.user_id != user_id:
        raise AuthorizationError("Access denied for this task.")
    return task


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: TaskCreateRequest,
    user_id: str = Depends(get_current_user),
    raw_api_key: str = Depends(get_raw_api_key),
    db: Session = Depends(get_db),
    executor: TaskExecutorService = Depends(get_executor),
    settings: Settings = Depends(get_settings),
) -> TaskResponse:
    from app.core.destinations import resolve_crm_target
    resolved_url = resolve_crm_target(payload.instruction, payload.target_url, user_id=user_id, settings=settings)
    plan = None
    if payload.enquiry_fields is not None:
        from app.planner.demo_enquiry import reviewed_enquiry_plan
        plan = reviewed_enquiry_plan(payload.enquiry_fields, settings=settings, target_url=resolved_url)
    task = TaskRecord(
        user_id=user_id,
        browser_session_id=payload.browser_session_id,
        instruction=payload.instruction,
        target_url=resolved_url,
        status="pending",
        max_llm_calls=payload.max_llm_calls or settings.max_llm_calls_per_task,
        max_total_tokens=payload.max_total_tokens or settings.max_total_tokens_per_task,
        checkpoint_json={"redact_screenshots": payload.redact_screenshots, "fresh_plan": payload.fresh_plan},
        plan_json=plan.model_dump(mode='json') if plan else None,
        intent_json=plan.intent.model_dump(mode='json') if plan else None,
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    if payload.execute_immediately:
        handled = False
        if payload.enquiry_fields is None:
            from app.workflows.compiler import match_compiled_skill, try_execute_compiled_skill
            compiled_wf = try_execute_compiled_skill(
                db,
                task=task,
                raw_api_key=raw_api_key,
                settings=settings,
            )
            if compiled_wf is not None:
                handled = True
            else:
                matched_wf = match_compiled_skill(db, user_id=user_id, message=task.instruction)
                if matched_wf is not None:
                    from app.workflows.replay import WorkflowReplayService
                    task.plan_json = {
                        "workflow_id": matched_wf.id,
                        "workflow_version": matched_wf.version,
                        "params": {},
                        "prepared_workflow": True,
                        "allow_self_healing": False,
                        "redact_screenshots": payload.redact_screenshots,
                    }
                    db.commit()
                    task = await WorkflowReplayService(
                        settings=settings,
                        browser_manager=executor.browser_manager,
                        gateway=executor.gateway,
                    ).execute_workflow(
                        db,
                        workflow_id=matched_wf.id,
                        user_id=user_id,
                        params={},
                        browser_session_id=task.browser_session_id,
                        allow_self_healing=False,
                        redact_screenshots=payload.redact_screenshots,
                        deterministic_only=True,
                        prepared_task_id=task.id,
                        raw_api_key="",
                    )
                    handled = True
        if not handled and payload.enquiry_fields is None:
            from app.productivity.zcrm_direct import try_execute_zcrm_direct
            handled = try_execute_zcrm_direct(
                db,
                task=task,
                raw_api_key=raw_api_key,
                settings=settings,
            )
        if not handled:
            await executor.run_task(task.id)
            db.refresh(task)

    return _to_task_response(task, db, settings)


@router.post("/{task_id}/execute", response_model=TaskResponse)
async def execute_task(
    task_id: str,
    user_id: str = Depends(get_current_user),
    raw_api_key: str = Depends(get_raw_api_key),
    db: Session = Depends(get_db),
    executor: TaskExecutorService = Depends(get_executor),
    settings: Settings = Depends(get_settings),
) -> TaskResponse:
    task = _get_owned_task(db, task_id, user_id)
    if task.status in {"completed", "cancelled"}:
        raise PolicyViolationError(f"Task is already '{task.status}' and cannot be re-executed.")
    if (task.plan_json or {}).get('prepared_workflow'):
        from app.workflows.replay import WorkflowReplayService
        plan = task.plan_json
        task = await WorkflowReplayService(settings=settings, browser_manager=executor.browser_manager, gateway=executor.gateway).execute_workflow(
            db, workflow_id=plan['workflow_id'], user_id=user_id, params=plan.get('params', {}),
            browser_session_id=task.browser_session_id, allow_self_healing=plan.get('allow_self_healing', True),
            redact_screenshots=plan.get('redact_screenshots', False), prepared_task_id=task.id,
            raw_api_key=raw_api_key,
        )
    else:
        handled = False
        if task.plan_json is None:
            from app.workflows.compiler import match_compiled_skill, try_execute_compiled_skill
            compiled_wf = try_execute_compiled_skill(
                db,
                task=task,
                raw_api_key=raw_api_key,
                settings=settings,
            )
            if compiled_wf is not None:
                handled = True
            else:
                matched_wf = match_compiled_skill(db, user_id=user_id, message=task.instruction)
                if matched_wf is not None:
                    from app.workflows.replay import WorkflowReplayService
                    task.plan_json = {
                        "workflow_id": matched_wf.id,
                        "workflow_version": matched_wf.version,
                        "params": {},
                        "prepared_workflow": True,
                        "allow_self_healing": False,
                        "redact_screenshots": False,
                    }
                    db.commit()
                    task = await WorkflowReplayService(
                        settings=settings,
                        browser_manager=executor.browser_manager,
                        gateway=executor.gateway,
                    ).execute_workflow(
                        db,
                        workflow_id=matched_wf.id,
                        user_id=user_id,
                        params={},
                        browser_session_id=task.browser_session_id,
                        allow_self_healing=False,
                        redact_screenshots=False,
                        deterministic_only=True,
                        prepared_task_id=task.id,
                        raw_api_key="",
                    )
                    handled = True
        if not handled and task.plan_json is None:
            from app.productivity.zcrm_direct import try_execute_zcrm_direct
            handled = try_execute_zcrm_direct(
                db,
                task=task,
                raw_api_key=raw_api_key,
                settings=settings,
            )
        if not handled:
            await executor.run_task(task.id)
    db.refresh(task)
    return _to_task_response(task, db, settings)


@router.get("", response_model=list[TaskResponse])
def list_tasks(
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status_filter: str | None = Query(default=None, alias="status"),
    has_extraction: bool | None = Query(default=None, description='Filter tasks by availability of extracted report data'),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[TaskResponse]:
    q = db.query(TaskRecord).filter(TaskRecord.user_id == user_id)
    if status_filter:
        q = q.filter(TaskRecord.status == status_filter)
    if has_extraction is not None:
        extraction_exists = db.query(ExtractionResultRecord.id).filter(
            ExtractionResultRecord.task_id == TaskRecord.id,
            ExtractionResultRecord.user_id == user_id).exists()
        q = q.filter(extraction_exists if has_extraction else ~extraction_exists)
    tasks = q.order_by(TaskRecord.created_at.desc()).offset(offset).limit(limit).all()
    return [_to_task_response(t, db, settings) for t in tasks]


@router.get("/{task_id}", response_model=TaskResponse)
def get_task(
    task_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TaskResponse:
    task = _get_owned_task(db, task_id, user_id)
    return _to_task_response(task, db, settings)


@router.post("/{task_id}/cancel", response_model=TaskResponse)
def cancel_task(
    task_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TaskResponse:
    task = _get_owned_task(db, task_id, user_id)
    task.cancel_requested = True
    from app.db.models import ConversationMessageRecord
    from app.core.task_summary import task_summary_text
    if task.status not in {"completed", "failed"}:
        task.status = "cancelled"
    assistant = db.query(ConversationMessageRecord).filter_by(task_id=task.id, user_id=task.user_id, role='assistant').first()
    if assistant:
        assistant.content = task_summary_text(task)
    db.commit()
    db.refresh(task)
    event_bus.publish(task.id, "task_cancelled", {"status": "cancelled"})
    return _to_task_response(task, db, settings)


@router.get("/{task_id}/review", response_model=TaskReviewResponse)
def review_task(
    task_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TaskReviewResponse:
    task = _get_owned_task(db, task_id, user_id)
    actions = (
        db.query(ActionLogRecord)
        .filter(ActionLogRecord.task_id == task.id)
        .order_by(ActionLogRecord.step_index.asc(), ActionLogRecord.created_at.asc())
        .all()
    )
    approvals = (
        db.query(ApprovalRequestRecord)
        .filter(ApprovalRequestRecord.task_id == task.id)
        .order_by(ApprovalRequestRecord.created_at.desc())
        .all()
    )
    extractions = (
        db.query(ExtractionResultRecord)
        .filter(ExtractionResultRecord.task_id == task.id)
        .order_by(ExtractionResultRecord.extracted_at.desc())
        .all()
    )
    screenshots = (
        db.query(ScreenshotEvidenceRecord)
        .filter(ScreenshotEvidenceRecord.task_id == task.id)
        .order_by(ScreenshotEvidenceRecord.created_at.asc())
        .all()
    )
    llm_logs = (
        db.query(LLMUsageLogRecord)
        .filter(LLMUsageLogRecord.task_id == task.id)
        .order_by(LLMUsageLogRecord.created_at.asc())
        .all()
    )

    ext_responses = [
        ExtractionResultResponse(
            id=e.id,
            task_id=e.task_id,
            source_url=e.source_url,
            columns_json=e.columns_json,
            rows_json=e.rows_json,
            raw_row_count=e.raw_row_count,
            deduped_row_count=e.deduped_row_count,
            expected_row_count=e.expected_row_count,
            count_verified=e.count_verified,
            duplicates_removed=e.duplicates_removed,
            excel_available=bool(e.excel_file_path),
            excel_download_url=f"/api/v1/results/{task.id}/excel" if e.excel_file_path else None,
            metadata_json=e.metadata_json,
            extracted_at=e.extracted_at,
        )
        for e in extractions
    ]

    ss_responses = [
        ScreenshotEvidenceResponse(
            id=s.id,
            task_id=s.task_id,
            label=s.label,
            source_url=s.source_url,
            redacted=s.redacted,
            download_url=f"/api/v1/results/{task.id}/screenshots/{s.id}",
            created_at=s.created_at,
        )
        for s in screenshots
    ]

    return TaskReviewResponse(
        task=_to_task_response(task, db, settings),
        actions=[ActionLogResponse.model_validate(a) for a in actions],
        approvals=[ApprovalRequestResponse.model_validate(ap) for ap in approvals],
        extractions=ext_responses,
        screenshots=ss_responses,
        llm_logs=[LLMUsageLogResponse.model_validate(lg) for lg in llm_logs],
    )


@router.get("/{task_id}/events")
async def stream_task_events(
    task_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    _get_owned_task(db, task_id, user_id)

    async def event_generator():
        async for evt in event_bus.subscribe(task_id, replay_history=True):
            yield f"event: {evt['event']}\ndata: {json.dumps(evt, default=str)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
