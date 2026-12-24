"""Module 2: Bulk Operator — batch workflow execution with approval, dedup, partial failures & report."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError
from app.core.security import canonical_hash
from app.db.models import BulkBatchItemRecord, BulkBatchRecord, WorkflowRecord, OperationClaimRecord
from app.core.events import event_bus
from app.productivity.safety import claim, validated_params, workflow_digest, utc
from app.productivity.excel_input import get_owned_upload
from app.productivity.report_studio import generate_report
from app.workflows.service import get_owned_workflow


def get_owned_batch(db: Session, batch_id: str, user_id: str) -> BulkBatchRecord:
    rec = db.query(BulkBatchRecord).filter(BulkBatchRecord.id == batch_id).first()
    if not rec:
        raise NotFoundError(f"Bulk batch '{batch_id}' not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("Access denied for this batch.")
    return rec


def create_bulk_batch_preview(
    db: Session,
    *,
    user_id: str,
    upload_id: str,
    workflow_id: str,
    name: str = "Bulk Execution",
    batch_size: int = 25,
    concurrency: int = 1,
) -> BulkBatchRecord:
    upload = get_owned_upload(db, upload_id, user_id)
    wf = get_owned_workflow(db, workflow_id, user_id)
    valid_rows = upload.valid_rows_json or []
    for row in valid_rows:
        validated_params(wf, row["data"])

    batch = BulkBatchRecord(
        user_id=user_id,
        upload_id=upload.id,
        workflow_id=wf.id,
        workflow_version=wf.version,
        name=name,
        status="preview",
        batch_size=max(1, batch_size),
        concurrency=max(1, min(concurrency, 5)),
        scope_hash="pending",
        approval_status="pending",
        total_records=len(valid_rows) + len(upload.duplicate_rows_json or []),
        skipped_count=len(upload.duplicate_rows_json or []),
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)

    for entry in valid_rows:
        db.add(
            BulkBatchItemRecord(
                batch_id=batch.id,
                row_number=int(entry.get("row_number") or 0),
                record_hash=entry["record_hash"],
                params_json=entry["data"],
                status="pending",
            )
        )
    for entry in upload.duplicate_rows_json or []:
        db.add(BulkBatchItemRecord(batch_id=batch.id, row_number=entry['row_number'],
            record_hash=canonical_hash(entry['data']), params_json=entry['data'],
            status='skipped', error_message='Duplicate uploaded record.'))
    db.commit()
    batch.scope_hash = batch_scope(db, batch, wf)
    db.commit()
    return batch


def batch_scope(db: Session, batch: BulkBatchRecord, wf: WorkflowRecord) -> str:
    items = db.query(BulkBatchItemRecord).filter_by(batch_id=batch.id).order_by(BulkBatchItemRecord.row_number).all()
    return canonical_hash({"workflow": workflow_digest(wf), "upload": batch.upload_id,
                           "batch_size": batch.batch_size, "concurrency": batch.concurrency,
                           "records": [{"row": i.row_number, "params": i.params_json} for i in items]})


def validate_batch_scope(db: Session, batch: BulkBatchRecord, wf: WorkflowRecord) -> None:
    if wf.version != batch.workflow_version or batch_scope(db, batch, wf) != batch.scope_hash:
        batch.approval_status = "invalidated"
        db.commit()
        raise PolicyViolationError("Batch records or workflow changed; create a new preview and approval.")


def approve_bulk_batch(
    db: Session,
    *,
    batch_id: str,
    user_id: str,
    expected_scope_hash: str | None = None,
) -> BulkBatchRecord:
    batch = get_owned_batch(db, batch_id, user_id)
    if batch.status not in {"preview", "approved"}:
        raise PolicyViolationError("Only a preview batch can be approved.")
    validate_batch_scope(db, batch, get_owned_workflow(db, batch.workflow_id, user_id))
    if expected_scope_hash and expected_scope_hash != batch.scope_hash:
        batch.approval_status = "invalidated"
        db.commit()
        raise PolicyViolationError("Batch scope has changed. Approval invalidated.")
    batch.approval_status = "approved"
    batch.approved_by = user_id
    batch.status = "approved"
    db.commit()
    db.refresh(batch)
    return batch


async def execute_bulk_batch(
    db: Session,
    *,
    batch_id: str,
    user_id: str,
    storage_dir: Path,
    item_runner: Callable[..., Awaitable[dict[str, Any]]],
    bind_item: bool = False,
    item_timeout: float = 180,
) -> BulkBatchRecord:
    """Execute an approved bulk batch safely (dedup, no retry on uncertain mods, partial failures)."""
    batch = get_owned_batch(db, batch_id, user_id)
    if batch.approval_status != "approved":
        raise PolicyViolationError("Bulk batch must be explicitly approved before execution.")

    wf = get_owned_workflow(db, batch.workflow_id, user_id)
    validate_batch_scope(db, batch, wf)
    if batch.status in {"completed", "completed_with_errors", "cancelled"}:
        return batch
    if batch.status not in {"approved", "paused"} or batch.cancel_requested:
        raise PolicyViolationError("Batch cannot execute in its current state.")
    claim_key = canonical_hash({"batch_execution": batch.id})
    claim(db, key=claim_key, user_id=user_id, operation="bulk", entity_id=batch.id)
    batch.status = "running"
    db.commit()

    items = (
        db.query(BulkBatchItemRecord)
        .filter(BulkBatchItemRecord.batch_id == batch.id)
        .order_by(BulkBatchItemRecord.row_number.asc())
        .all()
    )

    seen_succeeded_hashes: set[str] = {
        i.record_hash for i in items if i.status == "succeeded"
    }
    sem = asyncio.Semaphore(max(1, batch.concurrency))

    async def _run_one(item: BulkBatchItemRecord) -> None:
        if item.status == "succeeded":
            return
        if item.status == "unconfirmed":
            # NEVER automatically retry uncertain external modifications!
            return
        if item.record_hash in seen_succeeded_hashes:
            item.status = "skipped"
            item.error_message = "Duplicate record already executed in this batch."
            db.commit()
            return

        async with sem:
            db.refresh(batch)
            if batch.cancel_requested or batch.status == "paused":
                return
            record_key = canonical_hash({'bulk_record': user_id, 'workflow': workflow_digest(wf), 'params': item.params_json})
            try:
                claim(db, key=record_key, user_id=user_id, operation='bulk_record', entity_id=item.id)
            except PolicyViolationError:
                item.status = 'skipped'
                item.error_message = 'This workflow and record already have a durable execution claim.'
                db.commit()
                return
            lock = db.get(OperationClaimRecord, claim_key)
            lock.created_at = datetime.now(timezone.utc)
            item.status = "running"
            db.commit()  # durable checkpoint BEFORE invoking a potentially modifying workflow
            event_bus.publish(batch.id, "batch_item_started", {"row": item.row_number})
            t0 = time.perf_counter()
            try:
                operation = item_runner(wf, item.params_json, item.id) if bind_item else item_runner(wf, item.params_json)
                res = await asyncio.wait_for(operation, timeout=item_timeout)
                status = str(res.get("status", "unconfirmed"))
                if status not in {"succeeded", "failed", "skipped", "unconfirmed"}:
                    status = "unconfirmed"
                item.status = status
                item.task_id = res.get("task_id")
                item.error_message = res.get("error")
                item.duration_ms = (time.perf_counter() - t0) * 1000.0
                item.executed_at = datetime.now(timezone.utc)
                batch.llm_calls_used += int(res.get("llm_calls", 0))
                if status == "succeeded":
                    seen_succeeded_hashes.add(item.record_hash)
            except Exception:
                db.refresh(item)  # preserve the task reference persisted by replay before interruption
                item.status = "unconfirmed"
                item.error_message = "Execution interrupted; review task evidence before any retry."
                item.duration_ms = (time.perf_counter() - t0) * 1000.0
                item.executed_at = datetime.now(timezone.utc)
            db.commit()
            from sqlalchemy import func
            counts = dict(db.query(BulkBatchItemRecord.status, func.count(BulkBatchItemRecord.id)).filter_by(
                batch_id=batch.id).group_by(BulkBatchItemRecord.status).all())
            for state in ('succeeded', 'failed', 'skipped', 'unconfirmed'):
                setattr(batch, state + '_count', counts.get(state, 0))
            db.commit()
            event_bus.publish(batch.id, "batch_item_completed", {"row": item.row_number, "status": item.status, "counts": counts})

    # Execute in configured batch_size chunks
    pending = [i for i in items if i.status == "pending"]
    for start in range(0, len(pending), batch.batch_size):
        db.refresh(batch)
        if batch.cancel_requested:
            batch.status = "cancelled"
            break
        if batch.status == "paused":
            break
        chunk = pending[start : start + batch.batch_size]
        await asyncio.gather(*[_run_one(item) for item in chunk])

    db.refresh(batch)
    if batch.cancel_requested:
        batch.status = 'cancelled'
        for item in items:
            if item.status == 'pending':
                item.status = 'skipped'
                item.error_message = 'Cancelled before execution.'
        db.commit()

    # Recompute counts
    items = (
        db.query(BulkBatchItemRecord)
        .filter(BulkBatchItemRecord.batch_id == batch.id)
        .order_by(BulkBatchItemRecord.row_number.asc())
        .all()
    )
    batch.succeeded_count = sum(1 for i in items if i.status == "succeeded")
    batch.failed_count = sum(1 for i in items if i.status == "failed")
    batch.skipped_count = sum(1 for i in items if i.status == "skipped")
    batch.unconfirmed_count = sum(1 for i in items if i.status == "unconfirmed")

    if not batch.cancel_requested and batch.status != "paused":
        batch.status = "completed" if batch.failed_count == 0 and batch.unconfirmed_count == 0 else "completed_with_errors"

    # Generate downloadable batch execution report (0 LLM calls)
    report_rows = [
        {
            **{k: v for k, v in (i.params_json or {}).items()},
            "Row": i.row_number,
            "Status": i.status,
            "Task ID": i.task_id or "",
            "Duration (ms)": round(i.duration_ms or 0.0, 2),
            "Error": i.error_message or "",
        }
        for i in items
    ]
    failed_rows = [r for r in report_rows if r["Status"] in {"failed", "unconfirmed"}]
    report = generate_report(
        db,
        user_id=user_id,
        storage_dir=storage_dir,
        name=f"bulk_report_{batch.id[:8]}",
        rows=report_rows,
        file_format="xlsx",
        batch_id=batch.id,
        summary_stats={
            "total_records": batch.total_records,
            "succeeded": batch.succeeded_count,
            "failed": batch.failed_count,
            "skipped": batch.skipped_count,
            "unconfirmed": batch.unconfirmed_count,
            "llm_calls_used": batch.llm_calls_used,
        },
        failed_rows=failed_rows,
        evidence_refs=[i.task_id for i in items if i.task_id],
    )
    batch.report_id = report.id
    db.query(OperationClaimRecord).filter_by(key=claim_key).delete()
    db.commit()
    db.refresh(batch)
    event_bus.publish(batch.id, "batch_completed", {"status": batch.status, "report_id": report.id})
    return batch


def recover_bulk_batch(db: Session, *, batch_id: str, user_id: str, stale_seconds: float) -> BulkBatchRecord:
    batch = get_owned_batch(db, batch_id, user_id)
    key = canonical_hash({"batch_execution": batch.id})
    lock = db.get(OperationClaimRecord, key)
    if lock and (datetime.now(timezone.utc) - utc(lock.created_at)).total_seconds() < stale_seconds:
        raise PolicyViolationError("Batch worker may still be active; recovery is blocked until its timeout.")
    items = db.query(BulkBatchItemRecord).filter_by(batch_id=batch.id, status="running").all()
    for item in items:
        item.status = "unconfirmed"
        item.error_message = "Worker interrupted after execution claim; manual evidence review required."
    batch.unconfirmed_count = db.query(BulkBatchItemRecord).filter_by(batch_id=batch.id, status='unconfirmed').count() + len(items)
    if lock:
        db.delete(lock)
    if batch.status not in {"cancelled", "completed", "completed_with_errors"}:
        batch.status = "paused"
    db.commit()
    return batch
