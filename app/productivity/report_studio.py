"""Module 3: Report Studio — multi-sheet Excel & CSV generation (0 LLM calls)."""

from __future__ import annotations

import csv
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, ValidationFailedError
from app.db.models import (
    BulkBatchRecord,
    ExtractionResultRecord,
    ReportRecord,
    ScreenshotEvidenceRecord,
    TaskRecord,
)
from app.productivity.excel_input import sanitize_cell_formula, sanitize_filename


def generate_report(
    db: Session,
    *,
    user_id: str,
    storage_dir: Path,
    name: str,
    rows: list[dict[str, Any]],
    columns: list[str] | None = None,
    file_format: str = "xlsx",
    source_url: str | None = None,
    task_id: str | None = None,
    batch_id: str | None = None,
    summary_stats: dict[str, Any] | None = None,
    evidence_refs: list[str] | None = None,
    failed_rows: list[dict[str, Any]] | None = None,
    sheets: dict[str, list[dict[str, Any]]] | None = None,
    column_formats: dict[str, str] | None = None,
) -> ReportRecord:
    fmt = file_format.strip().lower()
    if fmt not in {"xlsx", "csv"}:
        raise ValidationFailedError("Report format must be xlsx or csv.")
    for model, identifier in ((TaskRecord, task_id), (BulkBatchRecord, batch_id)):
        if identifier:
            owner = db.get(model, identifier)
            if not owner or owner.user_id != user_id:
                raise AuthorizationError("Report association is unavailable to this user.")
    if sheets and fmt == "csv":
        raise ValidationFailedError("CSV supports one worksheet; request XLSX for multiple worksheets.")
    sheet_names = ["Records", "Summary", "Failed Records"]
    for title in sheets or {}:
        if (not title or len(title) > 31 or any(c in title for c in '[]:*?/\\')
                or title.lower() in {t.lower() for t in sheet_names}):
            raise ValidationFailedError("Worksheet names must be valid and unique.")
        sheet_names.append(title)

    effective_cols = list(columns or [])
    if not effective_cols and rows:
        effective_cols = list(rows[0].keys())
    if not effective_cols:
        effective_cols = ["Status"]
    if len(effective_cols) != len(set(effective_cols)):
        raise ValidationFailedError("Report columns must be unique.")

    ts = datetime.now(timezone.utc)
    safe_base = sanitize_filename(name).rsplit(".", 1)[0]
    reports_dir = storage_dir / "reports" / user_id
    reports_dir.mkdir(parents=True, exist_ok=True)
    out_path = reports_dir / f"{safe_base}_{uuid.uuid4().hex}.{fmt}"

    summary = {
        "total_records": len(rows),
        "failed_records": len(failed_rows or []),
        "successful_records": sum(r.get('Status') == 'succeeded' for r in rows) if any('Status' in r for r in rows) else len(rows) - len(failed_rows or []),
        "generated_at_utc": ts.isoformat(),
        "source_url": source_url or "",
        "evidence_refs": evidence_refs or [],
        **(summary_stats or {}),
    }
    for column in effective_cols:
        numbers = [r[column] for r in rows if isinstance(r.get(column), (int, float)) and not isinstance(r[column], bool)]
        if numbers:
            summary[f"{column}_statistics"] = {"count": len(numbers), "sum": sum(numbers), "min": min(numbers), "max": max(numbers)}

    def safe(value):
        if isinstance(value, (dict, list, tuple)):
            value = json.dumps(value, default=str, ensure_ascii=False)
        if isinstance(value, datetime) and value.tzinfo:
            value = value.isoformat()
        return sanitize_cell_formula(value)

    if fmt == "csv":
        with out_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow([safe(c) for c in effective_cols])
            for row in rows:
                writer.writerow([safe(row.get(c, "")) for c in effective_cols])
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Records"

        header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)

        for idx, col in enumerate(effective_cols, start=1):
            cell = ws.cell(row=1, column=idx, value=safe(col))
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="left", vertical="center")

        for r_idx, row in enumerate(rows, start=2):
            for c_idx, col in enumerate(effective_cols, start=1):
                cell = ws.cell(row=r_idx, column=c_idx, value=safe(row.get(col, "")))
                if col in (column_formats or {}):
                    cell.number_format = column_formats[col]

        for c_idx, col in enumerate(effective_cols, start=1):
            width = len(str(col))
            for r in rows[:100]:
                width = max(width, len(str(r.get(col, ""))))
            ws.column_dimensions[get_column_letter(c_idx)].width = min(max(width + 3, 12), 55)

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(effective_cols))}{max(len(rows) + 1, 1)}"

        # Summary & Evidence sheet
        s_ws = wb.create_sheet(title="Summary")
        s_ws.cell(row=1, column=1, value="Metric").font = Font(bold=True)
        s_ws.cell(row=1, column=2, value="Value").font = Font(bold=True)
        for idx, (k, v) in enumerate(summary.items(), start=2):
            s_ws.cell(row=idx, column=1, value=safe(str(k)))
            s_ws.cell(row=idx, column=2, value=sanitize_cell_formula(str(v)))
        s_ws.column_dimensions["A"].width = 28
        s_ws.column_dimensions["B"].width = 64

        if failed_rows:
            f_ws = wb.create_sheet(title="Failed Records")
            f_cols = list(failed_rows[0].keys())
            for c_idx, col in enumerate(f_cols, start=1):
                cell = f_ws.cell(row=1, column=c_idx, value=safe(col))
                cell.fill = PatternFill(start_color="991B1B", end_color="991B1B", fill_type="solid")
                cell.font = header_font
            for r_idx, row in enumerate(failed_rows, start=2):
                for c_idx, col in enumerate(f_cols, start=1):
                    f_ws.cell(row=r_idx, column=c_idx, value=sanitize_cell_formula(str(row.get(col, ""))))

        for title, sheet_rows in (sheets or {}).items():
            extra = wb.create_sheet(title)
            cols = list(dict.fromkeys(k for row in sheet_rows for k in row))
            for index, col in enumerate(cols, 1):
                cell = extra.cell(1, index, safe(col))
                cell.font, cell.fill = header_font, header_fill
            for row in sheet_rows:
                extra.append([safe(row.get(col, "")) for col in cols])
            extra.freeze_panes = "A2"
            if cols:
                extra.auto_filter.ref = extra.dimensions

        wb.save(str(out_path))

    rec = ReportRecord(
        user_id=user_id,
        task_id=task_id,
        batch_id=batch_id,
        name=name,
        file_format=fmt,
        file_path=str(out_path),
        source_url=source_url,
        record_count=len(rows),
        summary_json=summary,
        columns_json=effective_cols,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def generate_report_from_task(
    db: Session,
    *,
    task_id: str,
    user_id: str,
    storage_dir: Path,
    name: str,
    file_format: str = "xlsx",
    selected_columns: list[str] | None = None,
    column_formats: dict[str, str] | None = None,
) -> ReportRecord:
    ext = (
        db.query(ExtractionResultRecord)
        .filter(
            ExtractionResultRecord.task_id == task_id,
            ExtractionResultRecord.user_id == user_id,
        )
        .order_by(ExtractionResultRecord.extracted_at.desc())
        .first()
    )
    if not ext:
        raise NotFoundError(f"No extraction data found for task '{task_id}'.")
    if selected_columns and set(selected_columns) - set(ext.columns_json):
        raise ValidationFailedError("Selected columns are not present in the extraction.")
    screenshot_ids = [
        row[0]
        for row in db.query(ScreenshotEvidenceRecord.id)
        .filter(
            ScreenshotEvidenceRecord.task_id == task_id,
            ScreenshotEvidenceRecord.user_id == user_id,
        )
        .order_by(ScreenshotEvidenceRecord.created_at.asc())
        .all()
    ]
    evidence_refs = list(dict.fromkeys([ext.id, *screenshot_ids]))
    return generate_report(
        db,
        user_id=user_id,
        storage_dir=storage_dir,
        name=name,
        rows=ext.rows_json or [],
        columns=selected_columns or ext.columns_json,
        file_format=file_format,
        source_url=ext.source_url,
        task_id=task_id,
        summary_stats={
            "raw_row_count": ext.raw_row_count,
            "deduped_row_count": ext.deduped_row_count,
            "duplicates_removed": ext.duplicates_removed,
            "count_verified": ext.count_verified,
        },
        evidence_refs=evidence_refs,
        column_formats=column_formats,
    )


def get_owned_report(db: Session, report_id: str, user_id: str) -> ReportRecord:
    rec = db.query(ReportRecord).filter(ReportRecord.id == report_id).first()
    if not rec:
        raise NotFoundError(f"Report '{report_id}' not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("Access denied for this report.")
    return rec
