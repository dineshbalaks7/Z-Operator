"""Table record normalization, deduplication, count verification, and OpenPyXL Excel generation."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.core.security import canonical_hash, redact_obj

_EMPTY_STATE_ROW_RE = re.compile(
    r"^(?:no\s+(?:matching\s+)?(?:leads?|enquir(?:y|ies)|inquir(?:y|ies)|customers?|"
    r"records?|results?|data|items?|entries|rows?|follow[- ]?ups?|quotations?|opportunities?)"
    r"\s+(?:found|available|match|to display|yet)\b|no\s+data\b|nothing\s+found\b|no\s+results\b)",
    re.IGNORECASE,
)


def _is_empty_state_row(row: dict[str, Any], header_count: int) -> bool:
    if header_count < 3:
        return False
    non_empty = [str(v).strip() for v in row.values() if str(v or "").strip() != ""]
    return len(non_empty) == 1 and bool(_EMPTY_STATE_ROW_RE.match(non_empty[0]))


def deduplicate_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Preserve order while removing exact duplicate records."""
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    removed = 0
    for row in rows:
        digest = canonical_hash(row)
        if digest in seen:
            removed += 1
            continue
        seen.add(digest)
        unique.append(row)
    return unique, removed


def process_extracted_table(
    *,
    headers: list[str],
    rows: list[dict[str, Any]],
    expected_row_count: int | None = None,
    deduplicate: bool = True,
    redact_sensitive: bool = False,
) -> dict[str, Any]:
    """Normalize, optionally deduplicate and redact, and verify record counts."""
    effective_headers_pre = list(headers)
    filtered_input = [
        r for r in rows
        if not _is_empty_state_row(r, len(effective_headers_pre) or len(r))
    ]
    raw_count = len(filtered_input)
    working_rows = [redact_obj(r, mask_contact=redact_sensitive) for r in filtered_input]
    duplicates_removed = 0
    if deduplicate:
        working_rows, duplicates_removed = deduplicate_rows(working_rows)

    effective_headers = list(headers)
    if not effective_headers and working_rows:
        effective_headers = list(working_rows[0].keys())

    deduped_count = len(working_rows)
    count_verified = True if expected_row_count is None else (deduped_count == expected_row_count)

    return {
        "columns": effective_headers,
        "rows": working_rows,
        "raw_row_count": raw_count,
        "deduped_row_count": deduped_count,
        "expected_row_count": expected_row_count,
        "duplicates_removed": duplicates_removed,
        "count_verified": count_verified,
    }


def export_records_to_excel(
    *,
    output_path: Path,
    columns: list[str],
    rows: list[dict[str, Any]],
    source_url: str,
    extracted_at: datetime | None = None,
    metadata: dict[str, Any] | None = None,
) -> Path:
    """Create a polished OpenPyXL Excel workbook with Data and Metadata sheets."""
    from app.productivity.excel_input import sanitize_cell_formula
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ts = (extracted_at or datetime.now(timezone.utc)).isoformat()

    wb = Workbook()
    ws = wb.active
    ws.title = "Extracted Records"

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    effective_cols = list(columns) or (list(rows[0].keys()) if rows else ["Value"])
    for col_idx, col_name in enumerate(effective_cols, start=1):
        cell = ws.cell(row=1, column=col_idx, value=sanitize_cell_formula(col_name))
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")

    for row_idx, record in enumerate(rows, start=2):
        for col_idx, col_name in enumerate(effective_cols, start=1):
            ws.cell(row=row_idx, column=col_idx, value=sanitize_cell_formula(record.get(col_name, "")))

    # Auto-size columns within sane bounds
    for col_idx, col_name in enumerate(effective_cols, start=1):
        max_len = len(str(col_name))
        for record in rows[:100]:
            max_len = max(max_len, len(str(record.get(col_name, ""))))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 12), 55)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(effective_cols))}{max(len(rows) + 1, 1)}"

    # Evidence / Metadata sheet
    meta_ws = wb.create_sheet(title="Evidence Metadata")
    meta_rows: list[tuple[str, str]] = []
    receipt = metadata.get("proof_receipt") if isinstance(metadata, dict) else None
    if isinstance(receipt, dict):
        filters_txt = "; ".join(receipt.get("filters_applied") or []) or "None (all records)"
        meta_rows.extend([
            ("Proof Receipt ID", str(receipt.get("receipt_id", ""))),
            ("Proof SHA-256", str(receipt.get("sha256", ""))),
            ("Execution Mode", str(receipt.get("execution_mode", ""))),
            ("Count Verified", "Yes" if receipt.get("count_verified") else "No"),
            ("Rows Scanned / Returned", f"{receipt.get('rows_scanned', 0)} / {receipt.get('rows_returned', 0)}"),
            ("Filters Applied", filters_txt),
            ("Verified At (UTC)", str(receipt.get("verified_at_utc", ts))),
        ])
    meta_rows.extend([
        ("Source URL", source_url),
        ("Extracted At (UTC)", ts),
        ("Total Records", str(len(rows))),
    ])
    if metadata:
        for k, v in metadata.items():
            if k == "proof_receipt":
                continue
            meta_rows.append((str(k), str(v)))
    meta_ws.cell(row=1, column=1, value="Field").font = Font(bold=True)
    meta_ws.cell(row=1, column=2, value="Value").font = Font(bold=True)
    for idx, (k, v) in enumerate(meta_rows, start=2):
        meta_ws.cell(row=idx, column=1, value=sanitize_cell_formula(k))
        meta_ws.cell(row=idx, column=2, value=sanitize_cell_formula(v))
    meta_ws.column_dimensions["A"].width = 28
    meta_ws.column_dimensions["B"].width = 72

    wb.save(str(output_path))
    return output_path
