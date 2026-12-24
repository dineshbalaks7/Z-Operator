"""Extracted JSON results, Excel downloads, and screenshot evidence APIs."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.exceptions import AuthorizationError, NotFoundError
from app.core.security import get_current_user
from app.db.models import ExtractionResultRecord, ScreenshotEvidenceRecord, TaskRecord
from app.schemas.extraction import ExtractionResultResponse

router = APIRouter(prefix="/api/v1/results", tags=["Results & Downloads"])


def _verify_task_owner(db: Session, task_id: str, user_id: str) -> TaskRecord:
    task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
    if not task:
        raise NotFoundError(f"Task '{task_id}' not found.")
    if task.user_id != user_id:
        raise AuthorizationError("Access denied for this task.")
    return task


@router.get("/{task_id}", response_model=list[ExtractionResultResponse])
def get_task_results(
    task_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ExtractionResultResponse]:
    _verify_task_owner(db, task_id, user_id)
    results = (
        db.query(ExtractionResultRecord)
        .filter(ExtractionResultRecord.task_id == task_id)
        .order_by(ExtractionResultRecord.extracted_at.desc())
        .all()
    )
    return [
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
            excel_download_url=f"/api/v1/results/{task_id}/excel" if e.excel_file_path else None,
            metadata_json=e.metadata_json,
            extracted_at=e.extracted_at,
        )
        for e in results
    ]


@router.get("/{task_id}/excel")
def download_excel_report(
    task_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    _verify_task_owner(db, task_id, user_id)
    ext = (
        db.query(ExtractionResultRecord)
        .filter(
            ExtractionResultRecord.task_id == task_id,
            ExtractionResultRecord.excel_file_path.isnot(None),
        )
        .order_by(ExtractionResultRecord.extracted_at.desc())
        .first()
    )
    if not ext or not ext.excel_file_path:
        raise NotFoundError(f"No Excel report available for task '{task_id}'.")
    path = Path(ext.excel_file_path)
    if not path.exists():
        raise NotFoundError("Excel report file is missing from storage.")
    return FileResponse(
        path=str(path),
        filename=f"z_operator_report_{task_id[:8]}.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.get("/{task_id}/screenshots/{screenshot_id}")
def download_screenshot(
    task_id: str,
    screenshot_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    _verify_task_owner(db, task_id, user_id)
    ss = (
        db.query(ScreenshotEvidenceRecord)
        .filter(
            ScreenshotEvidenceRecord.id == screenshot_id,
            ScreenshotEvidenceRecord.task_id == task_id,
        )
        .first()
    )
    if not ss:
        raise NotFoundError(f"Screenshot '{screenshot_id}' not found.")
    path = Path(ss.file_path)
    if not path.exists():
        raise NotFoundError("Screenshot file is missing from storage.")
    return FileResponse(path=str(path), filename=f"{ss.label}.png", media_type="image/png")
