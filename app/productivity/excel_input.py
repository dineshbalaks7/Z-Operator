"""Module 1: Excel & CSV Input Engine with formula-injection, size, and filename protection."""

from __future__ import annotations

import csv
import io
import re
import math
import uuid
from datetime import date, datetime
from zipfile import ZipFile, BadZipFile
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError, ValidationFailedError
from app.core.security import canonical_hash
from app.db.models import UploadedFileRecord

_ALLOWED_EXTENSIONS = {".xlsx", ".csv"}
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._\-]")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def sanitize_filename(filename: str) -> str:
    """Prevent path traversal and unsafe characters in uploaded filenames."""
    base = Path(filename or "upload.csv").name
    cleaned = _SAFE_NAME_RE.sub("_", base).lstrip(".")
    if not cleaned:
        cleaned = "upload.csv"
    return cleaned[:180]


def sanitize_cell_formula(value: Any) -> Any:
    """Neutralize Excel/CSV formula injection (=, +, -, @, tab, CR prefixes)."""
    if isinstance(value, str) and (len(value) > 32767 or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', value)):
        raise ValidationFailedError("Cell contains prohibited control characters or exceeds 32767 characters.")
    if isinstance(value, str) and (value.startswith(_FORMULA_PREFIXES) or value.lstrip().startswith(_FORMULA_PREFIXES)):
        return "'" + value
    return value


def _validate_cell_type(value: Any, expected_type: str) -> tuple[bool, Any]:
    if value is None or str(value).strip() == "":
        return True, ""
    if expected_type == "email":
        s = str(value).strip()
        return bool(_EMAIL_RE.match(s)), s
    if expected_type == "number":
        try:
            numeric = str(value).strip()
            if numeric.startswith(("'+", "'-")):
                numeric = numeric[1:]
            number = float(numeric.replace(",", ""))
            return math.isfinite(number), number
        except ValueError:
            return False, value
    if expected_type == "boolean":
        low = str(value).strip().lower()
        if low in {"true", "1", "yes", "y"}:
            return True, True
        if low in {"false", "0", "no", "n"}:
            return True, False
        return False, value
    if expected_type == "date":
        try:
            text = str(value).strip()
            parsed = datetime.fromisoformat(text).date() if 'T' in text or ' ' in text else date.fromisoformat(text)
            return True, parsed.isoformat()
        except ValueError:
            return False, value
    return True, sanitize_cell_formula(str(value).strip())


def _headers(values: list[Any]) -> list[str]:
    columns = [str(c).strip() if c is not None and str(c).strip() else f"col_{i+1}" for i, c in enumerate(values)]
    for column in columns:
        sanitize_cell_formula(column)
    if not columns or len(columns) > 256 or len(columns) != len(set(columns)) or "__row_number" in columns:
        raise ValidationFailedError("Headers must be unique, non-reserved, and limited to 256 columns.")
    return columns


def parse_spreadsheet_bytes(
    *,
    content: bytes,
    filename: str,
    max_size_mb: int = 10,
    max_rows: int = 5000,
    sheet_name: str | None = None,
) -> tuple[str, list[str], str, list[str], list[dict[str, Any]], int]:
    """Parse XLSX or CSV safely (macros/formulas never executed).

    Returns: (file_format, sheet_names, selected_sheet, columns, rows, empty_rows_skipped)
    """
    max_bytes = max_size_mb * 1024 * 1024
    if len(content) == 0:
        raise ValidationFailedError("Uploaded file is empty.")
    if len(content) > max_bytes:
        raise ValidationFailedError(
            f"Uploaded file exceeds maximum allowed size of {max_size_mb} MB."
        )

    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise PolicyViolationError(
            f"Unsupported file format '{ext}'. Only .xlsx and .csv are allowed."
        )

    # Reject macro-enabled OLE/ZIP signatures masked as .xlsx
    if ext == ".xlsx" and not content.startswith(b"PK"):
        raise PolicyViolationError("Invalid XLSX archive signature.")
    if ext == ".xlsx":
        try:
            with ZipFile(io.BytesIO(content)) as archive:
                members = archive.infolist()
                if len(members) > 2000 or sum(m.file_size for m in members) > max_bytes * 20:
                    raise PolicyViolationError("XLSX expanded archive exceeds safety limits.")
                for member in members:
                    name = member.filename.lower()
                    if "vbaproject" in name or "/embeddings/" in name or "/externallinks/" in name or "../" in name:
                        raise PolicyViolationError("Macros, embedded objects and external workbook links are prohibited.")
                if "[Content_Types].xml" not in archive.namelist():
                    raise ValidationFailedError("Invalid XLSX workbook.")
        except BadZipFile as exc:
            raise ValidationFailedError("Invalid XLSX archive.") from exc

    empty_skipped = 0
    rows: list[dict[str, Any]] = []
    columns: list[str] = []
    sheet_names: list[str] = []
    selected = ""

    if ext == ".csv":
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("latin-1", errors="replace")
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        if header is None:
            raise ValidationFailedError("CSV file contains no header or data rows.")
        columns = _headers(header)
        sheet_names = ["CSV"]
        selected = "CSV"
        for line_idx, raw_row in enumerate(reader, start=2):
            if line_idx > max_rows + 1001:
                raise ValidationFailedError("File contains too many empty or data rows.")
            if any('\x00' in value for value in raw_row):
                raise ValidationFailedError("CSV contains prohibited NUL characters.")
            if len(raw_row) > len(columns):
                raise ValidationFailedError(f"Row {line_idx} has more cells than headers.")
            if not any(str(c).strip() for c in raw_row):
                empty_skipped += 1
                continue
            if len(rows) >= max_rows:
                raise ValidationFailedError(f"Row count exceeds maximum limit of {max_rows}.")
            record = {
                col: sanitize_cell_formula(raw_row[i].strip() if i < len(raw_row) else "")
                for i, col in enumerate(columns)
            }
            record["__row_number"] = line_idx
            rows.append(record)
        return "csv", sheet_names, selected, columns, rows, empty_skipped

    # XLSX (read_only=True, data_only=False -> macros/formulas never executed, formula strings caught & neutralized)
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except Exception as exc:
        raise ValidationFailedError("Invalid or unsupported XLSX workbook.") from exc
    try:
        sheet_names = list(wb.sheetnames)
        if not sheet_names:
            raise ValidationFailedError("Excel workbook has no worksheets.")
        if sheet_name:
            if sheet_name not in sheet_names:
                raise ValidationFailedError(
                    f"Worksheet '{sheet_name}' not found. Available: {sheet_names}"
                )
            selected = sheet_name
        else:
            selected = sheet_names[0]

        ws = wb[selected]
        if (ws.max_column or 0) > 256 or (ws.max_row or 0) > max_rows + 1001:
            raise ValidationFailedError("Worksheet dimensions exceed configured limits.")
        header_row = None
        for line_idx, raw_row in enumerate(ws.iter_rows(values_only=True), start=1):
            if header_row is None:
                if not any(c is not None and str(c).strip() != "" for c in raw_row):
                    empty_skipped += 1
                    continue
                header_row = [
                    str(c).strip() if c is not None and str(c).strip() != "" else f"col_{i+1}"
                    for i, c in enumerate(raw_row)
                ]
                columns = _headers(header_row)
                continue

            if not any(c is not None and str(c).strip() != "" for c in raw_row):
                empty_skipped += 1
                continue
            if len(rows) >= max_rows:
                raise ValidationFailedError(f"Row count exceeds maximum limit of {max_rows}.")
            record = {
                col: sanitize_cell_formula("" if i >= len(raw_row) or raw_row[i] is None else
                                          raw_row[i].isoformat() if isinstance(raw_row[i], (date, datetime)) else raw_row[i])
                for i, col in enumerate(columns)
            }
            record["__row_number"] = line_idx
            rows.append(record)
    finally:
        wb.close()

    if not columns:
        raise ValidationFailedError('Worksheet contains no header row.')
    return "xlsx", sheet_names, selected, columns, rows, empty_skipped


def validate_and_classify_rows(
    rows: list[dict[str, Any]],
    *,
    required_fields: list[str] | None = None,
    field_types: dict[str, str] | None = None,
    column_mapping: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Classify rows into (valid_rows, invalid_rows, duplicate_rows)."""
    req = set(required_fields or [])
    ftypes = field_types or {}
    cmap = column_mapping or {}
    if any(t not in {"string", "email", "number", "boolean", "date"} for t in ftypes.values()):
        raise ValidationFailedError("Unsupported field type.")
    if rows:
        columns = set(rows[0]) - {"__row_number"}
        if set(cmap) - columns:
            raise ValidationFailedError("Column mapping references unknown source columns.")
        targets = [cmap.get(c, c) for c in columns]
        if len(set(targets)) != len(targets) or any(not t.strip() or t == "__row_number" for t in targets):
            raise ValidationFailedError("Column mapping targets must be unique and non-reserved.")

    valid_rows: list[dict[str, Any]] = []
    invalid_rows: list[dict[str, Any]] = []
    duplicate_rows: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()

    for row in rows:
        row_num = row.get("__row_number")
        data = {k: v for k, v in row.items() if k != "__row_number"}
        mapped: dict[str, Any] = {}
        for col, val in data.items():
            target_key = cmap.get(col, col)
            mapped[target_key] = val

        errors: list[str] = []
        for field in req:
            val = mapped.get(field)
            if val is None or str(val).strip() == "":
                errors.append(f"Missing required field '{field}'")

        for field, expected_t in ftypes.items():
            if field in mapped:
                ok, coerced = _validate_cell_type(mapped[field], expected_t)
                if not ok:
                    errors.append(f"Field '{field}' has invalid {expected_t} value '{mapped[field]}'")
                else:
                    mapped[field] = coerced

        if errors:
            invalid_rows.append({"row_number": row_num, "data": mapped, "errors": errors})
            continue

        digest = canonical_hash(mapped)
        if digest in seen_hashes:
            duplicate_rows.append({"row_number": row_num, "data": mapped, "reason": "Duplicate record"})
            continue
        seen_hashes.add(digest)
        valid_rows.append({"row_number": row_num, "record_hash": digest, "data": mapped})

    return valid_rows, invalid_rows, duplicate_rows


def store_upload(
    db: Session,
    *,
    user_id: str,
    storage_dir: Path,
    filename: str,
    content: bytes,
    max_size_mb: int = 10,
    max_rows: int = 5000,
    sheet_name: str | None = None,
    required_fields: list[str] | None = None,
    field_types: dict[str, str] | None = None,
    column_mapping: dict[str, str] | None = None,
) -> UploadedFileRecord:
    try:
        fmt, sheets, selected, cols, rows, empty_skipped = parse_spreadsheet_bytes(
            content=content, filename=filename, max_size_mb=max_size_mb, max_rows=max_rows, sheet_name=sheet_name)
    except (csv.Error, ValueError, TypeError) as exc:
        raise ValidationFailedError("Spreadsheet could not be parsed safely.") from exc
    valid, invalid, dups = validate_and_classify_rows(
        rows,
        required_fields=required_fields,
        field_types=field_types,
        column_mapping=column_mapping,
    )

    safe_name = sanitize_filename(filename)
    upload_dir = storage_dir / "uploads" / user_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    # Persist bytes using deterministic safe name
    out_path = upload_dir / f"{uuid.uuid4().hex}_{safe_name}"
    out_path.write_bytes(content)

    rec = UploadedFileRecord(
        user_id=user_id,
        original_filename=filename[:256],
        safe_filename=safe_name,
        file_format=fmt,
        file_path=str(out_path),
        size_bytes=len(content),
        sheet_names_json=sheets,
        selected_sheet=selected,
        columns_json=cols,
        column_mapping_json=column_mapping or {},
        valid_rows_json=valid,
        invalid_rows_json=invalid,
        duplicate_rows_json=dups,
        empty_rows_skipped=empty_skipped,
        total_rows=len(rows),
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def get_owned_upload(db: Session, upload_id: str, user_id: str) -> UploadedFileRecord:
    rec = db.query(UploadedFileRecord).filter(UploadedFileRecord.id == upload_id).first()
    if not rec:
        raise NotFoundError(f"Upload '{upload_id}' not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("Access denied for this uploaded file.")
    return rec


def remap_upload_columns(
    db: Session,
    *,
    upload_id: str,
    user_id: str,
    column_mapping: dict[str, str],
    required_fields: list[str] | None = None,
    field_types: dict[str, str] | None = None,
    sheet_name: str | None = None,
    max_size_mb: int = 10,
    max_rows: int = 5000,
) -> UploadedFileRecord:
    rec = get_owned_upload(db, upload_id, user_id)
    content = Path(rec.file_path).read_bytes()
    _, _, selected, cols, rows, empty_skipped = parse_spreadsheet_bytes(
        content=content,
        filename=rec.safe_filename,
        sheet_name=sheet_name or rec.selected_sheet,
        max_size_mb=max_size_mb,
        max_rows=max_rows,
    )
    valid, invalid, dups = validate_and_classify_rows(
        rows,
        required_fields=required_fields,
        field_types=field_types,
        column_mapping=column_mapping,
    )
    rec.selected_sheet = selected
    rec.columns_json = cols
    rec.column_mapping_json = column_mapping
    rec.valid_rows_json = valid
    rec.invalid_rows_json = invalid
    rec.duplicate_rows_json = dups
    rec.empty_rows_skipped = empty_skipped
    rec.total_rows = len(rows)
    db.commit()
    db.refresh(rec)
    return rec
