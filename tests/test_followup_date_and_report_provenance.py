"""Regression tests for Z-Ask date follow-up loops, constraint carry-over, and report provenance."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from app.api.instructions import FilterTableDateRequest, filter_table_by_date_endpoint
from app.api.productivity import create_report_direct
from app.db.models import ExtractionResultRecord, ScreenshotEvidenceRecord, TaskRecord
from app.executor.graph import TaskExecutorService
from app.llm.gateway import LLMGateway
from app.planner.engine import IntentPlannerEngine, build_zcrm_followup_date_plan
from app.productivity.report_studio import generate_report_from_task
from app.schemas.plan import ActionStep, ActionType
from app.schemas.productivity import ReportCreateRequest
from tests.conftest import FakeGroqClient


def test_followup_carries_over_new_lead_status_and_last_7_days():
    instr = (
        "Of those, show only leads created in the last 7 days.\n\n"
        "Conversation context:\n"
        "User: Open the CRM and show all new leads.\n"
        "Assistant: Found 40 matching records. See the results below."
    )
    plan = build_zcrm_followup_date_plan(instr, "http://localhost:5174")
    assert plan is not None
    assert plan.intent.intent == "extract_data"
    assert plan.intent.parameters == {"date_range": "last 7 days", "status": "New"}
    assert [s.action_type for s in plan.steps] == [
        ActionType.NAVIGATE,
        ActionType.SELECT_OPTION,
        ActionType.PAGINATE_AND_EXTRACT,
    ]
    assert plan.steps[0].target == "http://localhost:5174/leads"
    assert plan.steps[1].target == 'button[aria-label="Filter lead status"]'
    assert plan.steps[1].value == "New"
    assert plan.steps[2].parameters["date_filter"] == "last 7 days"
    assert plan.steps[2].parameters["filter_status"] == "New"


def test_reply_referencing_created_column_recovers_prior_date_filter_and_status():
    instr = (
        "Filter the previously extracted New leads by their Created column. Do not use the search box.\n\n"
        "Conversation context:\n"
        "User: Open the CRM and show all new leads.\n"
        "Assistant: Found 40 matching records. See the results below.\n"
        "User: Of those, show only leads created in the last 7 days.\n"
        "Assistant: The Z-CRM interface does not expose a built-in date range filter for leads."
    )
    plan = build_zcrm_followup_date_plan(instr, "http://localhost:5174")
    assert plan is not None
    assert plan.intent.parameters == {"date_range": "last 7 days", "status": "New"}
    assert plan.steps[1].value == "New"
    assert plan.steps[2].parameters["date_filter"] == "last 7 days"


def test_followup_carries_over_pending_high_enquiries_constraints():
    instr = (
        "Of those, show only created in the last 7 days.\n\n"
        "Conversation context:\n"
        "User: Open the CRM and show all pending enquiries with High priority.\n"
        "Assistant: Found 32 matching records."
    )
    plan = build_zcrm_followup_date_plan(instr, "http://localhost:5174")
    assert plan is not None
    assert plan.intent.parameters == {"date_range": "last 7 days", "status": "Pending", "priority": "High"}
    assert plan.steps[0].target == "http://localhost:5174/enquiries"
    assert [(s.target, s.value) for s in plan.steps[1:3]] == [
        ("#enquiries-filter-status", "Pending"),
        ("#enquiries-filter-priority", "High"),
    ]
    assert plan.steps[3].parameters["date_filter"] == "last 7 days"


@pytest.mark.asyncio
async def test_planner_engine_breaks_llm_date_clarification_loop(test_settings, db_session):
    cfg = test_settings.model_copy(update={"use_llm_for_chat": True})
    gateway = LLMGateway(cfg, client=FakeGroqClient())
    fake_result = AsyncMock(
        return_value=type(
            "R",
            (),
            {
                "data": {
                    "intent": {
                        "intent": "clarification_needed",
                        "summary": "Need date filter method",
                        "target_url": "http://localhost:5174/leads",
                        "parameters": {},
                        "missing_fields": ["date_filter_method"],
                        "clarification_question": "Z-CRM has no built-in date filter. Use search box?",
                        "confidence": 0.9,
                    },
                    "steps": [],
                    "expected_outcome": "",
                    "verification_rules": {},
                    "export_excel": False,
                },
                "cache_hit": False,
            },
        )()
    )
    gateway.complete_json = fake_result
    engine = IntentPlannerEngine(cfg, gateway)
    instr = (
        "Of those, show only leads created in the last 7 days.\n\n"
        "Conversation context:\n"
        "User: Open the CRM and show all new leads.\n"
        "Assistant: Found 40 matching records."
    )
    plan = await engine.build_initial_plan(
        db_session,
        user_id="user-a",
        task_id="t-1",
        instruction=instr,
        target_url="http://localhost:5174",
    )
    assert plan.intent.intent == "extract_data"
    assert plan.intent.parameters["status"] == "New"
    assert plan.intent.parameters["date_range"] == "last 7 days"
    assert plan.steps[2].parameters["date_filter"] == "last 7 days"


def test_executor_ignores_stale_date_filter_in_conversation_context(test_settings, db_manager):
    executor = TaskExecutorService(
        settings=test_settings,
        session_factory=db_manager.SessionLocal,
        gateway=LLMGateway(test_settings, client=FakeGroqClient()),
        browser_manager=None,
    )
    with db_manager.SessionLocal() as db:
        task = TaskRecord(
            user_id="user-a",
            instruction=(
                "Show all customers.\n\n"
                "Conversation context:\n"
                "User: Open the CRM and show all leads from the last 7 days."
            ),
        )
        db.add(task)
        db.commit()
        rec = executor._persist_extraction(
            db,
            {"task_id": task.id, "user_id": "user-a", "instruction": task.instruction, "plan_dict": {}},
            ActionStep(step_index=1, action_type=ActionType.PAGINATE_AND_EXTRACT, target="table"),
            {
                "headers": ["CUSTOMER", "CREATED"],
                "rows": [
                    {"CUSTOMER": "Old Customer", "CREATED": "Jan 01, 2020"},
                    {"CUSTOMER": "New Customer", "CREATED": date.today().strftime("%b %d, %Y")},
                ],
                "expected_row_count": 2,
                "pagination_complete": True,
                "source_url": "http://localhost:5174/customers",
            },
        )
        assert rec.deduped_row_count == 2
        assert "date_filter" not in (rec.metadata_json or {})


def test_filter_date_endpoint_narrows_rows_and_fails_safely():
    today = date.today()
    recent = (today - timedelta(days=2)).strftime("%b %d, %Y")
    old = (today - timedelta(days=15)).strftime("%b %d, %Y")
    res = filter_table_by_date_endpoint(
        FilterTableDateRequest(
            columns=["LEAD", "STATUS", "LAST CONTACTED", "CREATED"],
            rows=[
                {"LEAD": "Recent New", "STATUS": "New", "LAST CONTACTED": "—", "CREATED": recent},
                {"LEAD": "Old New", "STATUS": "New", "LAST CONTACTED": recent, "CREATED": old},
            ],
            date_filter="last 7 days",
            date_column="CREATED",
        ),
        user_id="user-a",
    )
    assert res.raw_row_count == 2
    assert res.deduped_row_count == 1
    assert [r["LEAD"] for r in res.rows] == ["Recent New"]
    assert res.date_filter_meta["column"] == "CREATED"
    assert res.date_filter_meta["date_filter_verified"] is True

    with pytest.raises(HTTPException) as exc:
        filter_table_by_date_endpoint(
            FilterTableDateRequest(
                columns=["LEAD", "STATUS"],
                rows=[{"LEAD": "A", "STATUS": "New"}],
                date_filter="last 7 days",
            ),
            user_id="user-a",
        )
    assert exc.value.status_code == 400


def test_report_provenance_includes_source_url_extraction_and_screenshot_refs(test_settings, db_session):
    task = TaskRecord(
        user_id="user-a",
        instruction="Open the CRM and show all pending enquiries with High priority.",
        target_url="http://localhost:5174/enquiries",
        status="completed",
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    ext = ExtractionResultRecord(
        task_id=task.id,
        user_id="user-a",
        source_url="http://localhost:5174/enquiries",
        columns_json=["CUSTOMER", "STATUS", "PRIORITY"],
        rows_json=[{"CUSTOMER": "Acme", "STATUS": "Pending", "PRIORITY": "High"}],
        raw_row_count=1,
        deduped_row_count=1,
        expected_row_count=1,
        count_verified=True,
    )
    ss = ScreenshotEvidenceRecord(
        task_id=task.id,
        user_id="user-a",
        label="extraction_evidence",
        source_url="http://localhost:5174/enquiries",
        file_path="data/artifacts/test/extraction_evidence.png",
    )
    db_session.add_all([ext, ss])
    db_session.commit()
    db_session.refresh(ext)
    db_session.refresh(ss)

    # 1. Direct POST /api/v1/reports with task_id (used by Download Excel / Telegram / Email)
    resp = create_report_direct(
        ReportCreateRequest(
            name="Pending High Enquiries",
            file_format="xlsx",
            rows=ext.rows_json,
            columns=ext.columns_json,
            task_id=task.id,
            evidence_refs=[ext.id],
        ),
        user_id="user-a",
        db=db_session,
        settings=test_settings,
    )
    assert resp.task_id == task.id
    assert resp.source_url == "http://localhost:5174/enquiries"
    assert resp.summary_json["source_url"] == "http://localhost:5174/enquiries"
    assert resp.summary_json["evidence_refs"] == [ext.id, ss.id]

    # Check workbook Summary sheet actually contains the provenance values
    from app.db.models import ReportRecord
    rec = db_session.get(ReportRecord, resp.id)
    wb = load_workbook(rec.file_path)
    summary_map = {
        ws_row[0].value: ws_row[1].value
        for ws_row in wb["Summary"].iter_rows(min_row=2)
    }
    assert summary_map["source_url"] == "http://localhost:5174/enquiries"
    assert ext.id in summary_map["evidence_refs"]
    assert ss.id in summary_map["evidence_refs"]

    # 2. generate_report_from_task also includes screenshot evidence ref
    rep2 = generate_report_from_task(
        db_session,
        task_id=task.id,
        user_id="user-a",
        storage_dir=test_settings.storage_path,
        name="Pending High From Task",
        file_format="xlsx",
    )
    assert rep2.source_url == "http://localhost:5174/enquiries"
    assert rep2.summary_json["evidence_refs"] == [ext.id, ss.id]
