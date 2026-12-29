"""Phase 3 Backend APIs: Excel Input, Bulk Operator, Report Studio, Delivery, Scheduler, Watcher & Notifications."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_browser_manager, get_db, get_gateway
from app.browser.manager import BrowserSessionManager
from app.core.config import Settings, get_settings
from app.core.exceptions import AuthorizationError, NotFoundError, ValidationFailedError, PolicyViolationError
from app.core.events import event_bus
from app.core.security import get_current_user, get_raw_api_key
from app.db.models import (
    BulkBatchItemRecord,
    BulkBatchRecord,
    DeliveryLogRecord,
    NotificationRecord,
    ReportRecord,
    ScheduleRecord,
    ScheduleRunRecord,
    UploadedFileRecord,
    WatcherRecord,
)
from app.llm.gateway import LLMGateway
from app.productivity.bulk import (
    approve_bulk_batch,
    create_bulk_batch_preview,
    execute_bulk_batch,
    get_owned_batch,
    recover_bulk_batch,
)
from app.productivity.delivery import approve_delivery, create_delivery_preview, execute_delivery, recover_delivery, get_owned_delivery
from app.productivity.excel_input import get_owned_upload, remap_upload_columns, store_upload
from app.productivity.report_studio import generate_report, generate_report_from_task, get_owned_report
from app.productivity.runtime import run_saved_workflow
from app.productivity.safety import utc
from app.productivity.scheduler import (
    create_schedule,
    get_owned_schedule,
    validate_schedule_scope,
)
from app.productivity.watcher import evaluate_watcher_update
from app.schemas.productivity import (
    BulkBatchApproveRequest,
    BulkBatchCreateRequest,
    BulkBatchResponse,
    DeliveryPreviewRequest,
    DeliveryResponse,
    NotificationResponse,
    NotificationEmailRequest,
    ReportCreateFromTaskRequest,
    ReportCreateRequest,
    ReportResponse,
    ScheduleCreateRequest,
    ScheduleResponse,
    UploadRemapRequest,
    UploadResponse,
    WatcherCheckRequest,
    WatcherCreateRequest,
    WatcherResponse,
)
from app.workflows.service import get_owned_workflow
from app.schemas.workflow import WorkflowValidateParamsRequest

router = APIRouter(prefix="/api/v1")


def _upload_to_resp(rec: UploadedFileRecord) -> UploadResponse:
    return UploadResponse(
        id=rec.id,
        original_filename=rec.original_filename,
        safe_filename=rec.safe_filename,
        file_format=rec.file_format,
        size_bytes=rec.size_bytes,
        sheet_names_json=rec.sheet_names_json or [],
        selected_sheet=rec.selected_sheet,
        columns_json=rec.columns_json or [],
        column_mapping_json=rec.column_mapping_json or {},
        valid_count=len(rec.valid_rows_json or []),
        invalid_count=len(rec.invalid_rows_json or []),
        duplicate_count=len(rec.duplicate_rows_json or []),
        empty_rows_skipped=rec.empty_rows_skipped,
        total_rows=rec.total_rows,
        preview_valid=(rec.valid_rows_json or [])[:10],
        invalid_rows_json=rec.invalid_rows_json or [],
        duplicate_rows_json=rec.duplicate_rows_json or [],
        created_at=rec.created_at,
    )


def _batch_to_resp(b: BulkBatchRecord) -> BulkBatchResponse:
    return BulkBatchResponse(
        id=b.id,
        upload_id=b.upload_id,
        workflow_id=b.workflow_id,
        workflow_version=b.workflow_version,
        name=b.name,
        status=b.status,
        batch_size=b.batch_size,
        concurrency=b.concurrency,
        scope_hash=b.scope_hash,
        approval_status=b.approval_status,
        total_records=b.total_records,
        succeeded_count=b.succeeded_count,
        failed_count=b.failed_count,
        skipped_count=b.skipped_count,
        unconfirmed_count=b.unconfirmed_count,
        llm_calls_used=b.llm_calls_used,
        report_id=b.report_id,
        report_download_url=f"/api/v1/reports/{b.report_id}/download" if b.report_id else None,
        created_at=b.created_at,
        updated_at=b.updated_at,
    )


def _report_to_resp(r: ReportRecord) -> ReportResponse:
    return ReportResponse(
        id=r.id,
        task_id=r.task_id,
        batch_id=r.batch_id,
        name=r.name,
        file_format=r.file_format,
        source_url=r.source_url,
        record_count=r.record_count,
        summary_json=r.summary_json or {},
        columns_json=r.columns_json or [],
        download_url=f"/api/v1/reports/{r.id}/download",
        created_at=r.created_at,
    )


# --- Module 1: Excel & CSV Input Engine ---
@router.post("/uploads", response_model=UploadResponse, status_code=status.HTTP_201_CREATED, tags=["Excel Input (Phase 3)"])
async def upload_spreadsheet(
    file: UploadFile = File(...),
    sheet_name: str | None = Form(default=None),
    required_fields_json: str = Form(default="[]"),
    column_mapping_json: str = Form(default="{}"),
    field_types_json: str = Form(default="{}"),
    workflow_id: str | None = Form(default=None),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UploadResponse:
    content = await file.read(settings.max_upload_size_mb * 1024 * 1024 + 1)
    try:
        req_fields = json.loads(required_fields_json or "[]")
        cmap = json.loads(column_mapping_json or "{}")
        field_types = json.loads(field_types_json or "{}")
        if (not isinstance(req_fields, list) or not all(isinstance(v, str) for v in req_fields)
                or not isinstance(cmap, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in cmap.items())
                or not isinstance(field_types, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in field_types.items())):
            raise ValueError()
    except (ValueError, TypeError) as exc:
        raise ValidationFailedError("Upload validation fields must contain correctly typed JSON.") from exc
    if workflow_id:
        wf = get_owned_workflow(db, workflow_id, user_id)
        req_fields += [p['name'] for p in wf.parameters_schema_json if p.get('required', True) and p.get('default') is None]
        field_types.update({p['name']: p['param_type'] for p in wf.parameters_schema_json if p['param_type'] in {'number', 'boolean'}})
    rec = store_upload(
        db,
        user_id=user_id,
        storage_dir=settings.storage_path,
        filename=file.filename or "upload.csv",
        content=content,
        max_size_mb=settings.max_upload_size_mb,
        max_rows=settings.max_upload_rows,
        sheet_name=sheet_name,
        required_fields=req_fields,
        column_mapping=cmap,
        field_types=field_types,
    )
    return _upload_to_resp(rec)


@router.get("/uploads/{upload_id}", response_model=UploadResponse, tags=["Excel Input (Phase 3)"])
def get_upload(
    upload_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UploadResponse:
    return _upload_to_resp(get_owned_upload(db, upload_id, user_id))


@router.post("/uploads/{upload_id}/map-columns", response_model=UploadResponse, tags=["Excel Input (Phase 3)"])
def map_upload_columns(
    upload_id: str,
    payload: UploadRemapRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UploadResponse:
    if payload.workflow_id:
        wf = get_owned_workflow(db, payload.workflow_id, user_id)
        payload.required_fields += [p['name'] for p in wf.parameters_schema_json if p.get('required', True) and p.get('default') is None]
        payload.field_types.update({p['name']: p['param_type'] for p in wf.parameters_schema_json if p['param_type'] in {'number', 'boolean'}})
    rec = remap_upload_columns(
        db,
        upload_id=upload_id,
        user_id=user_id,
        column_mapping=payload.column_mapping,
        required_fields=payload.required_fields,
        field_types=payload.field_types,
        sheet_name=payload.sheet_name,
        max_size_mb=settings.max_upload_size_mb,
        max_rows=settings.max_upload_rows,
    )
    return _upload_to_resp(rec)


# --- Module 2: Bulk Operator ---
@router.post("/bulk/batches", response_model=BulkBatchResponse, status_code=status.HTTP_201_CREATED, tags=["Bulk Operator (Phase 3)"])
def create_batch(
    payload: BulkBatchCreateRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> BulkBatchResponse:
    return _batch_to_resp(
        create_bulk_batch_preview(
            db,
            user_id=user_id,
            upload_id=payload.upload_id,
            workflow_id=payload.workflow_id,
            name=payload.name,
            batch_size=payload.batch_size if 'batch_size' in payload.model_fields_set else settings.bulk_default_batch_size,
            concurrency=min(payload.concurrency, settings.bulk_max_concurrency),
        )
    )


@router.get("/bulk/batches/{batch_id}", response_model=BulkBatchResponse, tags=["Bulk Operator (Phase 3)"])
def get_batch(
    batch_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BulkBatchResponse:
    return _batch_to_resp(get_owned_batch(db, batch_id, user_id))


@router.get("/bulk/batches/{batch_id}/items", tags=["Bulk Operator (Phase 3)"])
def get_batch_items(
    batch_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    get_owned_batch(db, batch_id, user_id)
    items = (
        db.query(BulkBatchItemRecord)
        .filter(BulkBatchItemRecord.batch_id == batch_id)
        .order_by(BulkBatchItemRecord.row_number.asc())
        .all()
    )
    return [
        {
            "row_number": i.row_number,
            "status": i.status,
            "task_id": i.task_id,
            "error_message": i.error_message,
            "duration_ms": i.duration_ms,
            "params": i.params_json,
        }
        for i in items
    ]


@router.post("/bulk/batches/{batch_id}/approve", response_model=BulkBatchResponse, tags=["Bulk Operator (Phase 3)"])
def approve_batch(
    batch_id: str,
    payload: BulkBatchApproveRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BulkBatchResponse:
    return _batch_to_resp(
        approve_bulk_batch(
            db,
            batch_id=batch_id,
            user_id=user_id,
            expected_scope_hash=payload.expected_scope_hash,
        )
    )


@router.post("/bulk/batches/{batch_id}/execute", response_model=BulkBatchResponse, tags=["Bulk Operator (Phase 3)"])
async def run_batch(
    batch_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
    gateway: LLMGateway = Depends(get_gateway),
    settings: Settings = Depends(get_settings),
) -> BulkBatchResponse:
    async def _runner(wf, params, item_id):
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy import event
        from app.productivity.notifications import capture_lifecycle_notifications
        item_factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        event.listen(item_factory, 'before_flush', capture_lifecycle_notifications)
        with item_factory() as item_db:
            t = await run_saved_workflow(item_db, settings=settings, browser_manager=browser_manager,
                gateway=gateway, workflow_id=wf.id, user_id=user_id, params=params, batch_item_id=item_id)
        return {
            "status": "succeeded" if t.status == "completed" else "failed" if t.status == "failed" else "unconfirmed",
            "task_id": t.id,
            "error": t.error_message,
            "llm_calls": t.llm_calls_used or 0,
        }

    batch = await execute_bulk_batch(
        db,
        batch_id=batch_id,
        user_id=user_id,
        storage_dir=settings.storage_path,
        item_runner=_runner,
        bind_item=True,
        item_timeout=settings.task_timeout_seconds,
    )
    return _batch_to_resp(batch)


@router.post("/bulk/batches/{batch_id}/cancel", response_model=BulkBatchResponse, tags=["Bulk Operator (Phase 3)"])
def cancel_batch(
    batch_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BulkBatchResponse:
    batch = get_owned_batch(db, batch_id, user_id)
    if batch.status in {'completed', 'completed_with_errors', 'cancelled'}:
        return _batch_to_resp(batch)
    batch.cancel_requested = True
    batch.status = "cancelled"
    db.query(BulkBatchItemRecord).filter_by(batch_id=batch.id, status='pending').update(
        {'status': 'skipped', 'error_message': 'Cancelled before execution.'}, synchronize_session=False)
    batch.skipped_count = db.query(BulkBatchItemRecord).filter_by(batch_id=batch.id, status='skipped').count()
    db.commit()
    db.refresh(batch)
    return _batch_to_resp(batch)


# --- Module 3: Report Studio ---
@router.post("/reports", response_model=ReportResponse, status_code=status.HTTP_201_CREATED, tags=["Report Studio (Phase 3)"])
def create_report_direct(
    payload: ReportCreateRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ReportResponse:
    from app.db.models import ExtractionResultRecord, ScreenshotEvidenceRecord, TaskRecord
    resolved_source_url = (payload.source_url or "").strip() or None
    resolved_evidence_refs = list(payload.evidence_refs or [])
    if payload.task_id:
        owner = db.get(TaskRecord, payload.task_id)
        if not owner or owner.user_id != user_id:
            from app.core.exceptions import AuthorizationError
            raise AuthorizationError("Report association is unavailable to this user.")
        ext = (
            db.query(ExtractionResultRecord)
            .filter(
                ExtractionResultRecord.task_id == payload.task_id,
                ExtractionResultRecord.user_id == user_id,
            )
            .order_by(ExtractionResultRecord.extracted_at.desc())
            .first()
        )
        if ext:
            if not resolved_source_url and ext.source_url:
                resolved_source_url = ext.source_url
            resolved_evidence_refs.append(ext.id)
        ss_ids = [
            row[0]
            for row in db.query(ScreenshotEvidenceRecord.id)
            .filter(
                ScreenshotEvidenceRecord.task_id == payload.task_id,
                ScreenshotEvidenceRecord.user_id == user_id,
            )
            .order_by(ScreenshotEvidenceRecord.created_at.asc())
            .all()
        ]
        resolved_evidence_refs.extend(ss_ids)
    resolved_evidence_refs = list(dict.fromkeys(r for r in resolved_evidence_refs if r))

    rep = generate_report(
        db,
        user_id=user_id,
        storage_dir=settings.storage_path,
        name=payload.name,
        rows=payload.rows,
        columns=payload.columns,
        file_format=payload.file_format,
        source_url=resolved_source_url,
        task_id=payload.task_id,
        evidence_refs=resolved_evidence_refs,
        sheets=payload.sheets or None,
        column_formats=payload.column_formats or None,
    )
    return _report_to_resp(rep)


@router.post("/reports/from-task", response_model=ReportResponse, status_code=status.HTTP_201_CREATED, tags=["Report Studio (Phase 3)"])
def create_report_from_task(
    payload: ReportCreateFromTaskRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ReportResponse:
    rep = generate_report_from_task(
        db,
        task_id=payload.task_id,
        user_id=user_id,
        storage_dir=settings.storage_path,
        name=payload.name,
        file_format=payload.file_format,
        selected_columns=payload.selected_columns,
        column_formats=payload.column_formats,
    )
    return _report_to_resp(rep)


@router.get("/reports", response_model=list[ReportResponse], tags=["Report Studio (Phase 3)"])
def list_reports(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ReportResponse]:
    items = (
        db.query(ReportRecord)
        .filter(ReportRecord.user_id == user_id)
        .order_by(ReportRecord.created_at.desc())
        .all()
    )
    return [_report_to_resp(r) for r in items]


@router.get("/reports/{report_id}/download", tags=["Report Studio (Phase 3)"])
def download_report(
    report_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    rep = get_owned_report(db, report_id, user_id)
    path = Path(rep.file_path)
    if not path.exists():
        raise NotFoundError("Report file is missing from storage.")
    media = (
        "text/csv"
        if rep.file_format == "csv"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return FileResponse(path=str(path), filename=path.name, media_type=media)


# --- Modules 4, 5 & 9: Delivery & Audit ---
@router.post("/deliveries/preview", response_model=DeliveryResponse, status_code=status.HTTP_201_CREATED, tags=["Delivery & Audit (Phase 3)"])
def preview_delivery(
    payload: DeliveryPreviewRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DeliveryResponse:
    mode = settings.email_transport if payload.channel == "email" else settings.whatsapp_transport
    rec = create_delivery_preview(
        db,
        user_id=user_id,
        channel=payload.channel,
        recipients=payload.recipients,
        cc=payload.cc,
        bcc=payload.bcc,
        subject=payload.subject,
        message_template=payload.message_template,
        template_vars=payload.template_vars,
        report_id=payload.report_id,
        task_id=payload.task_id,
        workflow_id=payload.workflow_id,
        transport_mode=mode,
        whatsapp_template=payload.whatsapp_template,
    )
    return DeliveryResponse.model_validate(rec)


class DraftCopyRequest(BaseModel):
    raw_title: str = "Z-CRM Report"
    recipient_name: str = ""
    record_count: int | None = None


@router.post("/deliveries/draft-copy", tags=["Delivery & Audit (Phase 3)"])
async def draft_delivery_copy_endpoint(
    payload: DraftCopyRequest,
    user_id: str = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    """Use Groq LLM to rewrite a raw report/instruction title into a crisp email subject & body."""
    import json as _json
    import re as _re
    import httpx as _httpx
    from datetime import datetime as _dt

    raw_title = str(payload.raw_title or "Z-CRM Report").strip()
    recipient_name = str(payload.recipient_name or "").strip()
    record_count = payload.record_count

    # Clean deterministic fallback
    cleaned = _re.sub(
        r"^(open the crm,?\s*(and\s*)?|show\s*(me\s*)?|list\s*(all\s*)?|retrieve\s*(all\s*)?|get\s*(all\s*)?)",
        "",
        raw_title,
        flags=_re.I,
    ).strip(" .")
    cleaned = cleaned[:1].upper() + cleaned[1:] if cleaned else "Z-CRM Report"
    today = _dt.now().strftime("%b %d, %Y")
    fallback_subject = f"{cleaned} — {today}"
    first_name = recipient_name.split()[0] if recipient_name else "Team"
    count_phrase = f" ({record_count} records)" if record_count is not None else ""
    fallback_body = (
        f"Hi {first_name},\n\n"
        f"Please find attached the latest verified {cleaned}{count_phrase} from Z-CRM.\n\n"
        f"Best regards,\nZ-Operator"
    )

    api_key = (settings.groq_api_key or "").strip()
    if not api_key:
        return {"subject": fallback_subject, "body": fallback_body, "source": "fallback"}

    prompt = (
        f"Recipient name: {recipient_name or 'Team'}\n"
        f"Raw report/task title: {raw_title}\n"
        f"Record count: {record_count if record_count is not None else 'N/A'}\n"
        f"Date: {today}\n\n"
        "Write a concise, professional business email subject (max 65 chars, NO imperative prompt phrasing like 'Open the CRM') "
        "and a short 2-sentence email body referencing the attached Excel report. "
        'Respond ONLY with JSON: {"subject": "...", "body": "..."}'
    )
    try:
        async with _httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": settings.llm_model,
                    "reasoning_effort": "low",
                    "temperature": 0.2,
                    "max_tokens": 500,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": "You write crisp executive business email subjects and bodies as JSON."},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
        if resp.status_code == 200:
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = _json.loads(content)
            subj = str(parsed.get("subject") or "").strip()
            body = str(parsed.get("body") or "").strip()
            if subj and body:
                return {"subject": subj, "body": body, "source": "llm"}
    except Exception:
        pass
    return {"subject": fallback_subject, "body": fallback_body, "source": "fallback"}


@router.post("/deliveries/{delivery_id}/approve", response_model=DeliveryResponse, tags=["Delivery & Audit (Phase 3)"])
def approve_delivery_endpoint(
    delivery_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeliveryResponse:
    return DeliveryResponse.model_validate(
        approve_delivery(db, delivery_id=delivery_id, user_id=user_id)
    )


@router.post("/deliveries/{delivery_id}/reject", response_model=DeliveryResponse, tags=["Delivery & Audit (Phase 3)"])
def reject_delivery_endpoint(
    delivery_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeliveryResponse:
    from fastapi import HTTPException
    from app.db.models import DeliveryLogRecord
    record = db.query(DeliveryLogRecord).filter(DeliveryLogRecord.id == delivery_id, DeliveryLogRecord.user_id == user_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Delivery not found.")
    record.approval_status = "rejected"
    record.status = "cancelled"
    db.commit()
    db.refresh(record)
    return DeliveryResponse.model_validate(record)


@router.post("/deliveries/{delivery_id}/send", response_model=DeliveryResponse, tags=["Delivery & Audit (Phase 3)"])
def send_delivery_endpoint(
    delivery_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DeliveryResponse:
    return DeliveryResponse.model_validate(
        execute_delivery(db, delivery_id=delivery_id, user_id=user_id, settings=settings)
    )


@router.get("/deliveries", response_model=list[DeliveryResponse], tags=["Delivery & Audit (Phase 3)"])
def list_deliveries(
    channel: str | None = Query(default=None),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DeliveryResponse]:
    q = db.query(DeliveryLogRecord).filter(DeliveryLogRecord.user_id == user_id)
    if channel:
        q = q.filter(DeliveryLogRecord.channel == channel.lower())
    return [DeliveryResponse.model_validate(r) for r in q.order_by(DeliveryLogRecord.created_at.desc()).all()]


@router.get("/deliveries/config/status", tags=["Delivery & Audit (Phase 3)"])
def delivery_config_status(
    user_id: str = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Report non-secret transport readiness (never exposes credentials)."""
    return {
        "email": {
            "transport": settings.email_transport,
            "smtp_configured": bool(settings.smtp_host),
            "brevo_configured": bool(settings.brevo_api_key),
            "from_address": settings.smtp_from_address,
        },
        "whatsapp": {
            "transport": settings.whatsapp_transport,
            "official_api_configured": bool(
                settings.whatsapp_phone_number_id and settings.whatsapp_access_token
            ),
            "requires_approved_template": True,
            "recipient_delivery_confirmation_available": False,
            "limitation": (
                "Mock transport provides test acceptance only."
                if settings.whatsapp_transport == 'mock' else
                "Live delivery requires official credentials, an approved Meta template and compatible attachments."
            ),
        },
    }


# --- Module 6: Task Scheduler ---
@router.post("/schedules", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED, tags=["Scheduler (Phase 3)"])
def create_schedule_endpoint(
    payload: ScheduleCreateRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ScheduleResponse:
    rec = create_schedule(
        db,
        user_id=user_id,
        workflow_id=payload.workflow_id,
        name=payload.name,
        schedule_type=payload.schedule_type,
        tz_name=payload.timezone if 'timezone' in payload.model_fields_set else settings.scheduler_default_timezone,
        run_at=payload.run_at,
        interval_minutes=payload.interval_minutes,
        hour=payload.hour,
        minute=payload.minute,
        day_of_week=payload.day_of_week,
        day_of_month=payload.day_of_month,
        params=payload.params,
        authorize_recurring=payload.authorize_recurring,
        valid_days=payload.valid_days,
        misfire_policy=payload.misfire_policy,
        misfire_grace_seconds=payload.misfire_grace_seconds,
    )
    return ScheduleResponse.model_validate(rec)


@router.get("/schedules", response_model=list[ScheduleResponse], tags=["Scheduler (Phase 3)"])
def list_schedules(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ScheduleResponse]:
    items = (
        db.query(ScheduleRecord)
        .filter(ScheduleRecord.user_id == user_id)
        .order_by(ScheduleRecord.created_at.desc())
        .all()
    )
    return [ScheduleResponse.model_validate(i) for i in items]


@router.post("/schedules/{schedule_id}/pause", response_model=ScheduleResponse, tags=["Scheduler (Phase 3)"])
def pause_schedule(
    schedule_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScheduleResponse:
    rec = get_owned_schedule(db, schedule_id, user_id)
    rec.status = "paused"
    db.commit()
    db.refresh(rec)
    return ScheduleResponse.model_validate(rec)


@router.post("/schedules/{schedule_id}/resume", response_model=ScheduleResponse, tags=["Scheduler (Phase 3)"])
def resume_schedule(
    schedule_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScheduleResponse:
    rec = get_owned_schedule(db, schedule_id, user_id)
    if rec.status in {"cancelled", "completed"}:
        raise PolicyViolationError("A terminal schedule cannot be resumed.")
    validate_schedule_scope(db, rec)
    rec.status = "active"
    db.commit()
    db.refresh(rec)
    return ScheduleResponse.model_validate(rec)


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["Scheduler (Phase 3)"])
def cancel_schedule(
    schedule_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    rec = get_owned_schedule(db, schedule_id, user_id)
    rec.status = "cancelled"
    rec.next_run_at = None
    db.commit()


@router.get("/schedules/{schedule_id}/history", tags=["Scheduler (Phase 3)"])
def schedule_history(
    schedule_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    get_owned_schedule(db, schedule_id, user_id)
    runs = (
        db.query(ScheduleRunRecord)
        .filter(ScheduleRunRecord.schedule_id == schedule_id)
        .order_by(ScheduleRunRecord.started_at.desc())
        .all()
    )
    return [
        {
            "id": r.id,
            "occurrence_key": r.occurrence_key,
            "status": r.status,
            "task_id": r.task_id,
            "error_message": r.error_message,
            "started_at": utc(r.started_at),
            "finished_at": utc(r.finished_at) if r.finished_at else None,
        }
        for r in runs
    ]


# --- Module 7: Website Watcher ---
@router.post("/watchers", response_model=WatcherResponse, status_code=status.HTTP_201_CREATED, tags=["Website Watcher (Phase 3)"])
def create_watcher(
    payload: WatcherCreateRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WatcherResponse:
    from app.browser.policy import validate_destination_url
    validate_destination_url(payload.target_url, settings.parsed_allowed_hosts)
    if payload.workflow_id:
        get_owned_workflow(db, payload.workflow_id, user_id)
    from app.productivity.watcher import compare_snapshots
    compare_snapshots(previous_rows=[], current_rows=[], thresholds=payload.thresholds)
    rec = WatcherRecord(
        user_id=user_id,
        name=payload.name,
        target_url=payload.target_url,
        workflow_id=payload.workflow_id,
        key_field=payload.key_field,
        watch_fields_json=payload.watch_fields,
        ignore_fields_json=payload.ignore_fields,
        threshold_count_delta=payload.threshold_count_delta,
        thresholds_json=payload.thresholds,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return WatcherResponse.model_validate(rec)


@router.get("/watchers", response_model=list[WatcherResponse], tags=["Website Watcher (Phase 3)"])
def list_watchers(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WatcherResponse]:
    items = (
        db.query(WatcherRecord)
        .filter(WatcherRecord.user_id == user_id)
        .order_by(WatcherRecord.created_at.desc())
        .all()
    )
    return [WatcherResponse.model_validate(i) for i in items]


@router.post("/watchers/{watcher_id}/check", tags=["Website Watcher (Phase 3)"])
def check_watcher(
    watcher_id: str,
    payload: WatcherCheckRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    return evaluate_watcher_update(
        db,
        watcher_id=watcher_id,
        user_id=user_id,
        current_rows=payload.current_rows,
        dedup_window_seconds=settings.notification_dedup_window_seconds,
    )


# --- Module 8: Notifications ---
@router.get("/notifications", response_model=list[NotificationResponse], tags=["Notifications (Phase 3)"])
def list_notifications(
    unread_only: bool = Query(default=False),
    category: str | None = Query(default=None),
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[NotificationResponse]:
    q = db.query(NotificationRecord).filter(NotificationRecord.user_id == user_id)
    if category:
        q = q.filter(NotificationRecord.category == category)
    if unread_only:
        q = q.filter(NotificationRecord.is_read.is_(False))
    return [NotificationResponse.model_validate(n) for n in q.order_by(NotificationRecord.created_at.desc()).all()]


@router.post("/notifications/{notification_id}/read", response_model=NotificationResponse, tags=["Notifications (Phase 3)"])
def mark_notification_read(
    notification_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationResponse:
    rec = db.query(NotificationRecord).filter(NotificationRecord.id == notification_id).first()
    if not rec:
        raise NotFoundError(f"Notification '{notification_id}' not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("Access denied for this notification.")
    rec.is_read = True
    db.commit()
    db.refresh(rec)
    return NotificationResponse.model_validate(rec)

# Additional controls preserve the original synchronous execute endpoint.
@router.post('/bulk/batches/{batch_id}/pause', response_model=BulkBatchResponse, tags=['Bulk Operator (Phase 3)'])
def pause_batch(batch_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    batch = get_owned_batch(db, batch_id, user_id)
    if batch.status not in {'running', 'approved'}:
        raise PolicyViolationError('Only an approved or running batch can be paused.')
    batch.status = 'paused'
    db.commit()
    return _batch_to_resp(batch)


@router.post('/bulk/batches/{batch_id}/resume', response_model=BulkBatchResponse, tags=['Bulk Operator (Phase 3)'])
async def resume_batch(batch_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db),
                       browser_manager: BrowserSessionManager = Depends(get_browser_manager),
                       gateway: LLMGateway = Depends(get_gateway), settings: Settings = Depends(get_settings)):
    batch = get_owned_batch(db, batch_id, user_id)
    if batch.status != 'paused':
        raise PolicyViolationError('Batch must be paused before resuming.')
    return await run_batch(batch_id, user_id, db, browser_manager, gateway, settings)


@router.post('/bulk/batches/{batch_id}/recover', response_model=BulkBatchResponse, tags=['Bulk Operator (Phase 3)'])
def recover_batch(batch_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings)):
    return _batch_to_resp(recover_bulk_batch(db, batch_id=batch_id, user_id=user_id,
        stale_seconds=settings.task_timeout_seconds * 2))


@router.get('/bulk/batches/{batch_id}/events', tags=['Bulk Operator (Phase 3)'])
async def batch_events(batch_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    get_owned_batch(db, batch_id, user_id)
    async def stream():
        async for event in event_bus.subscribe(batch_id):
            yield f"event: {event['event']}\ndata: {json.dumps(event, default=str)}\n\n"
    return StreamingResponse(stream(), media_type='text/event-stream')


@router.post('/reports', response_model=ReportResponse, status_code=201, tags=['Report Studio (Phase 3)'])
def create_custom_report(payload: ReportCreateRequest, user_id: str = Depends(get_current_user),
                         db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    return _report_to_resp(generate_report(db, user_id=user_id, storage_dir=settings.storage_path,
                                           **payload.model_dump()))


@router.get('/schedules/{schedule_id}', response_model=ScheduleResponse, tags=['Scheduler (Phase 3)'])
def read_schedule(schedule_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    return ScheduleResponse.model_validate(get_owned_schedule(db, schedule_id, user_id))


@router.post('/schedules/{schedule_id}/run-now', tags=['Scheduler (Phase 3)'])
async def run_schedule_now(
    schedule_id: str,
    user_id: str = Depends(get_current_user),
    raw_api_key: str = Depends(get_raw_api_key),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    browser_manager: BrowserSessionManager = Depends(get_browser_manager),
    gateway: LLMGateway = Depends(get_gateway),
):
    from datetime import datetime, timezone
    from app.db.models import ScheduleRunRecord
    from app.productivity.safety import validated_params

    schedule = get_owned_schedule(db, schedule_id, user_id)
    if schedule.status == 'cancelled':
        raise PolicyViolationError('Cancelled schedules cannot be executed.')
    if schedule.is_running:
        raise PolicyViolationError('This schedule is already running.')
    wf = get_owned_workflow(db, schedule.workflow_id, user_id)
    validated_params(wf, schedule.params_json or {})

    now = datetime.now(timezone.utc)
    occ_key = f"manual:{now.isoformat()}"
    run = ScheduleRunRecord(
        schedule_id=schedule.id,
        user_id=user_id,
        occurrence_key=occ_key,
        status='running',
        started_at=now,
    )
    schedule.is_running = True
    schedule.last_run_at = now
    schedule.last_run_key = occ_key
    db.add(run)
    db.commit()
    db.refresh(run)

    try:
        task = await run_saved_workflow(
            db,
            settings=settings,
            browser_manager=browser_manager,
            gateway=gateway,
            workflow_id=wf.id,
            user_id=user_id,
            params=schedule.params_json or {},
            raw_api_key=raw_api_key,
        )
        run.status = task.status
        run.task_id = task.id
        run.error_message = task.error_message
        run.finished_at = datetime.now(timezone.utc)
        schedule.is_running = False
        db.commit()
        savings = (task.plan_json or {}).get('savings')
        return {
            'schedule_id': schedule.id,
            'run_id': run.id,
            'task_id': task.id,
            'status': task.status,
            'llm_tokens_used': int(task.llm_tokens_used or 0),
            'savings': savings,
            'error_message': task.error_message,
        }
    except Exception as exc:
        run.status = 'failed'
        run.error_message = str(exc)
        run.finished_at = datetime.now(timezone.utc)
        schedule.is_running = False
        db.commit()
        raise


@router.put('/schedules/{schedule_id}', response_model=ScheduleResponse, tags=['Scheduler (Phase 3)'])
def replace_schedule(schedule_id: str, payload: ScheduleCreateRequest,
                      user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    get_owned_schedule(db, schedule_id, user_id)
    values = payload.model_dump()
    values['tz_name'] = values.pop('timezone')
    return ScheduleResponse.model_validate(create_schedule(db, user_id=user_id,
        existing_schedule_id=schedule_id, **values))


def _owned_watcher(db, watcher_id, user_id):
    record = db.get(WatcherRecord, watcher_id)
    if not record:
        raise NotFoundError('Watcher not found.')
    if record.user_id != user_id:
        raise AuthorizationError('Access denied for this watcher.')
    return record


@router.get('/watchers/{watcher_id}', response_model=WatcherResponse, tags=['Website Watcher (Phase 3)'])
def get_watcher(watcher_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    return WatcherResponse.model_validate(_owned_watcher(db, watcher_id, user_id))


@router.put('/watchers/{watcher_id}', response_model=WatcherResponse, tags=['Website Watcher (Phase 3)'])
def update_watcher(watcher_id: str, payload: WatcherCreateRequest, user_id: str = Depends(get_current_user),
                   db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    from app.browser.policy import validate_destination_url
    from app.productivity.watcher import compare_snapshots
    record = _owned_watcher(db, watcher_id, user_id)
    validate_destination_url(payload.target_url, settings.parsed_allowed_hosts)
    if payload.workflow_id:
        get_owned_workflow(db, payload.workflow_id, user_id)
    compare_snapshots(previous_rows=[], current_rows=[], thresholds=payload.thresholds)
    for key, value in payload.model_dump().items():
        setattr(record, {'watch_fields': 'watch_fields_json', 'ignore_fields': 'ignore_fields_json',
                         'thresholds': 'thresholds_json'}.get(key, key), value)
    record.last_snapshot_json, record.last_snapshot_hash = [], None
    db.commit()
    return WatcherResponse.model_validate(record)


@router.post('/watchers/{watcher_id}/pause', response_model=WatcherResponse, tags=['Website Watcher (Phase 3)'])
def pause_watcher(watcher_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    record = _owned_watcher(db, watcher_id, user_id)
    record.status = 'paused'
    db.commit()
    return WatcherResponse.model_validate(record)


@router.post('/watchers/{watcher_id}/resume', response_model=WatcherResponse, tags=['Website Watcher (Phase 3)'])
def resume_watcher(watcher_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    record = _owned_watcher(db, watcher_id, user_id)
    record.status = 'active'
    db.commit()
    return WatcherResponse.model_validate(record)


@router.delete('/watchers/{watcher_id}', status_code=204, tags=['Website Watcher (Phase 3)'])
def delete_watcher(watcher_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    record = _owned_watcher(db, watcher_id, user_id)
    record.status = 'cancelled'
    db.commit()


@router.post('/watchers/{watcher_id}/run', tags=['Website Watcher (Phase 3)'])
async def run_watcher(watcher_id: str, payload: WorkflowValidateParamsRequest,
                      user_id: str = Depends(get_current_user),
                      raw_api_key: str = Depends(get_raw_api_key),
                      db: Session = Depends(get_db),
                      settings: Settings = Depends(get_settings),
                      browser_manager: BrowserSessionManager = Depends(get_browser_manager),
                      gateway: LLMGateway = Depends(get_gateway)):
    from app.extraction.date_filter import is_extraction_action
    from app.productivity.safety import needs_authorization, validated_params
    record = _owned_watcher(db, watcher_id, user_id)
    if record.status != 'active' or not record.workflow_id:
        raise PolicyViolationError('Watcher requires an active saved extraction workflow.')
    wf = get_owned_workflow(db, record.workflow_id, user_id)
    validated_params(wf, payload.params)
    if needs_authorization(wf):
        raise PolicyViolationError('Watcher workflows must be read-only extraction workflows.')
    compiled = (wf.preconditions_json or {}).get('compiled_skill') or {}
    is_compiled_api = bool(compiled.get('compiled') and compiled.get('mode') == 'zcrm_direct_api')
    has_extraction = is_compiled_api or any(
        is_extraction_action(s.get('action_type')) for s in (wf.actions_json or [])
    )
    if not has_extraction:
        raise PolicyViolationError(
            f"Workflow '{wf.name}' has no table extraction step to monitor. "
            "Link a read-only extraction workflow (e.g. 'Extract All Leads (Watcher Ready)' or a compiled Direct API skill)."
        )
    watcher_diffs: list = []
    task = await run_saved_workflow(db, settings=settings, browser_manager=browser_manager, gateway=gateway,
                                    workflow_id=wf.id, user_id=user_id, params=payload.params,
                                    raw_api_key=raw_api_key, watcher_diffs=watcher_diffs)
    db.refresh(record)
    diff = next((d for d in watcher_diffs if d.get('watcher_id') == record.id), None)
    return {
        'task_id': task.id,
        'status': task.status,
        'last_checked_at': record.last_checked_at,
        'last_snapshot_hash': record.last_snapshot_hash,
        'error_message': task.error_message,
        'savings': (task.plan_json or {}).get('savings'),
        'diff': diff,
    }

@router.post('/notifications/{notification_id}/email-preview', response_model=DeliveryResponse,
             status_code=201, tags=['Notifications (Phase 3)'])
def notification_email_preview(notification_id: str, payload: NotificationEmailRequest,
                               user_id: str = Depends(get_current_user), db: Session = Depends(get_db),
                               settings: Settings = Depends(get_settings)):
    record = db.get(NotificationRecord, notification_id)
    if not record:
        raise NotFoundError('Notification not found.')
    if record.user_id != user_id:
        raise AuthorizationError('Access denied for this notification.')
    return DeliveryResponse.model_validate(create_delivery_preview(db, user_id=user_id, channel='email',
        recipients=payload.recipients, subject='Z-Operator: ' + record.title,
        message_template=record.message, task_id=record.related_task_id,
        transport_mode=settings.email_transport))

@router.get('/deliveries/{delivery_id}', response_model=DeliveryResponse, tags=['Delivery & Audit (Phase 3)'])
def read_delivery(delivery_id: str, user_id: str = Depends(get_current_user), db: Session = Depends(get_db)):
    return DeliveryResponse.model_validate(get_owned_delivery(db, delivery_id, user_id))


@router.post('/deliveries/{delivery_id}/recover', response_model=DeliveryResponse, tags=['Delivery & Audit (Phase 3)'])
def recover_delivery_endpoint(delivery_id: str, user_id: str = Depends(get_current_user),
                               db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    return DeliveryResponse.model_validate(recover_delivery(db, delivery_id=delivery_id,
        user_id=user_id, stale_seconds=max(180, settings.task_timeout_seconds * 2)))
