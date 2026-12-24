"""Phase 3 tests: Excel/CSV Input Engine, Formula Injection, Bulk Operator & Report Studio."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from app.core.exceptions import PolicyViolationError, ValidationFailedError
from app.db.models import BulkBatchItemRecord
from app.productivity.bulk import (
    approve_bulk_batch,
    create_bulk_batch_preview,
    execute_bulk_batch,
)
from app.productivity.excel_input import (
    remap_upload_columns,
    sanitize_cell_formula,
    sanitize_filename,
    store_upload,
)
from app.productivity.report_studio import generate_report
from app.schemas.plan import ActionType
from app.schemas.workflow import WorkflowActionStep, WorkflowCreateRequest
from app.workflows.service import create_workflow


def _make_xlsx_bytes(rows: list[list], sheet_name: str = "Customers") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_excel_upload_validation_dedup_and_formula_injection(db_session, tmp_path: Path):
    assert ".." not in sanitize_filename("../../etc/passwd.xlsx")
    assert sanitize_cell_formula("=CMD|' /C calc'!A0").startswith("'")
    assert sanitize_cell_formula("+12345").startswith("'")

    # Reject disallowed extension
    with pytest.raises(PolicyViolationError):
        store_upload(
            db_session,
            user_id="user-a",
            storage_dir=tmp_path,
            filename="macro.xlsm",
            content=b"PK\x03\x04fake",
        )

    raw = _make_xlsx_bytes(
        [
            ["Full Name", "Email Address", "Note"],
            ["Priya Nair", "priya@example.com", "=SUM(A1:A2)"],
            ["", "", ""],  # empty row
            ["Priya Nair", "priya@example.com", "=SUM(A1:A2)"],  # duplicate
            ["Bad User", "not-an-email", "ok"],  # invalid email
            ["Liam Carter", "liam@example.com", "VIP"],
        ]
    )
    upload = store_upload(
        db_session,
        user_id="user-a",
        storage_dir=tmp_path,
        filename="customers.xlsx",
        content=raw,
        column_mapping={"Full Name": "customer", "Email Address": "email", "Note": "note"},
        required_fields=["customer", "email"],
        field_types={"email": "email"},
    )
    assert upload.file_format == "xlsx"
    assert upload.empty_rows_skipped == 1
    assert len(upload.valid_rows_json) == 2
    assert len(upload.invalid_rows_json) == 1
    assert len(upload.duplicate_rows_json) == 1
    # Formula injection neutralized!
    assert upload.valid_rows_json[0]["data"]["note"].startswith("'")

    # Remap works cleanly
    remapped = remap_upload_columns(
        db_session,
        upload_id=upload.id,
        user_id="user-a",
        column_mapping={"Full Name": "name", "Email Address": "email"},
        required_fields=["name", "email"],
    )
    assert remapped.column_mapping_json["Full Name"] == "name"


@pytest.mark.asyncio
async def test_bulk_operator_approval_partial_failure_and_report(db_session, tmp_path: Path):
    raw = _make_xlsx_bytes(
        [
            ["customer", "email"],
            ["Alice", "alice@example.com"],
            ["FailMe", "fail@example.com"],
            ["Uncertain", "uncertain@example.com"],
        ]
    )
    upload = store_upload(
        db_session,
        user_id="user-a",
        storage_dir=tmp_path,
        filename="bulk.xlsx",
        content=raw,
        required_fields=["customer", "email"],
    )
    wf = create_workflow(
        db_session,
        user_id="user-a",
        payload=WorkflowCreateRequest(
            name="Create Customer",
            allowed_domains=["127.0.0.1"],
            actions=[WorkflowActionStep(step_index=0, action_type=ActionType.NAVIGATE, target="http://127.0.0.1")],
        ),
    )

    batch = create_bulk_batch_preview(
        db_session,
        user_id="user-a",
        upload_id=upload.id,
        workflow_id=wf.id,
        name="Customer Import",
        batch_size=2,
        concurrency=1,
    )

    # Cannot execute without approval
    async def _noop_runner(_wf, _params):
        return {"status": "succeeded", "task_id": "t-1", "llm_calls": 0}

    with pytest.raises(PolicyViolationError):
        await execute_bulk_batch(
            db_session, batch_id=batch.id, user_id="user-a", storage_dir=tmp_path, item_runner=_noop_runner
        )

    # Wrong scope hash invalidates approval
    with pytest.raises(PolicyViolationError):
        approve_bulk_batch(db_session, batch_id=batch.id, user_id="user-a", expected_scope_hash="bad-hash")

    approve_bulk_batch(db_session, batch_id=batch.id, user_id="user-a", expected_scope_hash=batch.scope_hash)

    calls = 0

    async def _runner(_wf, params):
        nonlocal calls
        calls += 1
        if params["customer"] == "FailMe":
            return {"status": "failed", "error": "CRM validation error", "llm_calls": 0}
        if params["customer"] == "Uncertain":
            return {"status": "unconfirmed", "error": "Timeout after submit", "llm_calls": 0}
        return {"status": "succeeded", "task_id": f"task-{calls}", "llm_calls": 0}

    done = await execute_bulk_batch(
        db_session, batch_id=batch.id, user_id="user-a", storage_dir=tmp_path, item_runner=_runner
    )
    assert done.status == "completed_with_errors"
    assert done.succeeded_count == 1
    assert done.failed_count == 1
    assert done.unconfirmed_count == 1
    assert done.llm_calls_used == 0
    assert done.report_id is not None

    # Re-running MUST NOT retry the unconfirmed item or duplicate succeeded item!
    calls_before = calls
    await execute_bulk_batch(
        db_session, batch_id=batch.id, user_id="user-a", storage_dir=tmp_path, item_runner=_runner
    )
    assert calls == calls_before


def test_report_studio_excel_and_csv_generation(db_session, tmp_path: Path):
    rows = [{"ID": "ENQ-1", "Customer": "Priya", "Note": "=1+1"}]
    xlsx_rep = generate_report(
        db_session,
        user_id="user-a",
        storage_dir=tmp_path,
        name="Pending Report",
        rows=rows,
        file_format="xlsx",
        source_url="http://127.0.0.1:8000/demo-crm/enquiries",
        failed_rows=[{"Row": 2, "Error": "Missing field"}],
    )
    wb = load_workbook(xlsx_rep.file_path)
    assert "Records" in wb.sheetnames
    assert "Summary" in wb.sheetnames
    assert "Failed Records" in wb.sheetnames
    assert str(wb["Records"].cell(row=2, column=3).value).startswith("'")

    csv_rep = generate_report(
        db_session,
        user_id="user-a",
        storage_dir=tmp_path,
        name="Pending CSV",
        rows=rows,
        file_format="csv",
    )
    csv_text = Path(csv_rep.file_path).read_text(encoding="utf-8-sig")
    assert "'=1+1" in csv_text
