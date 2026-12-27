"""Regression tests for empty-state rows, ambiguous top-N ranking, and last-month/explicit date ranges."""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock

import pytest

from app.core.exceptions import ValidationFailedError
from app.db.models import TaskRecord
from app.executor.graph import TaskExecutorService
from app.extraction.date_filter import (
    apply_relative_date_filter,
    parse_date_filter_spec,
    resolve_date_bounds,
)
from app.extraction.exporter import process_extracted_table
from app.extraction.ranking import rank_amount_rows
from app.llm.gateway import LLMGateway
from app.planner.engine import IntentPlannerEngine, build_zcrm_followup_date_plan
from app.planner.outcomes import ambiguous_ranking_request, amount_ranking_request, ranking_direction
from app.schemas.plan import ActionStep, ActionType
from tests.conftest import FakeGroqClient


# --- 1. Empty-state row must NOT be extracted as 1 verified record ---

def test_process_extracted_table_strips_empty_state_placeholder_row():
    headers = ["LEAD", "COMPANY", "SOURCE", "STATUS", "VALUE", "LAST CONTACTED", "CREATED", "ACTIONS"]
    rows = [
        {
            "LEAD": "No leads found Try another filter or create a new lead.",
            "COMPANY": "",
            "SOURCE": "",
            "STATUS": "",
            "VALUE": "",
            "LAST CONTACTED": "",
            "CREATED": "",
            "ACTIONS": "",
        }
    ]
    processed = process_extracted_table(headers=headers, rows=rows, deduplicate=True)
    assert processed["raw_row_count"] == 0
    assert processed["deduped_row_count"] == 0
    assert processed["rows"] == []


def test_process_extracted_table_keeps_real_sparse_row():
    headers = ["LEAD", "COMPANY", "STATUS", "VALUE"]
    rows = [{"LEAD": "Alice", "COMPANY": "", "STATUS": "", "VALUE": ""}]
    processed = process_extracted_table(headers=headers, rows=rows, deduplicate=True)
    assert processed["raw_row_count"] == 1
    assert processed["deduped_row_count"] == 1


# --- 2. Ambiguous top-N ranking asks for criterion; explicit ranking honors limit & direction ---

@pytest.mark.parametrize(
    "instruction,expected",
    [
        ("Open the CRM and show the top 5 leads.", (5, "leads")),
        ("Show bottom 3 enquiries", (3, "enquiries")),
        ("Open the CRM and show the top 5 leads by value.", None),
        ("Rank those leads by Value descending and show only the top 5.", None),
        ("Show the top 5 newest leads.", None),
        ("Get the top 5 enquiries by amount", None),
    ],
)
def test_ambiguous_ranking_detection(instruction, expected):
    assert ambiguous_ranking_request(instruction) == expected


def test_amount_ranking_request_matches_leads_and_rank_phrasing():
    assert amount_ranking_request("Rank those leads by Value descending and show only the top 5.") == 5
    assert amount_ranking_request("Open the CRM and show the top 5 leads by value.") == 5
    assert amount_ranking_request("Show the bottom 3 leads by value.") == 3
    assert ranking_direction("Show the bottom 3 leads by value.") == "asc"
    assert ranking_direction("Rank those leads by Value descending and show only the top 5.") == "desc"


def test_rank_amount_rows_supports_ascending_and_descending():
    rows = [{"LEAD": "A", "VALUE": "$10,000"}, {"LEAD": "B", "VALUE": "$90,000"}, {"LEAD": "C", "VALUE": "$45,000"}]
    desc, d_meta = rank_amount_rows(["LEAD", "VALUE"], rows, 2, reverse=True)
    assert [r["LEAD"] for r in desc] == ["B", "C"]
    assert d_meta["sort_order"] == "desc"

    asc, a_meta = rank_amount_rows(["LEAD", "VALUE"], rows, 2, reverse=False)
    assert [r["LEAD"] for r in asc] == ["A", "C"]
    assert a_meta["sort_order"] == "asc"


@pytest.mark.asyncio
async def test_planner_engine_clarifies_ambiguous_top_5_leads(test_settings, db_session):
    cfg = test_settings.model_copy(update={"use_llm_for_chat": True})
    gateway = LLMGateway(cfg, client=FakeGroqClient())
    gateway.complete_json = AsyncMock(
        return_value=type(
            "R",
            (),
            {
                "data": {
                    "intent": {
                        "intent": "extract_data",
                        "summary": "Show top 5 leads",
                        "target_url": "http://localhost:5174/leads",
                        "parameters": {},
                        "missing_fields": [],
                        "clarification_question": None,
                        "confidence": 0.95,
                    },
                    "steps": [
                        {"step_index": 0, "action_type": "navigate", "target": "http://localhost:5174/leads"},
                        {"step_index": 1, "action_type": "paginate_and_extract", "target": 'table[data-testid="leads-table"]'},
                    ],
                    "expected_outcome": "Leads extracted",
                    "verification_rules": {"require_extraction": True},
                    "export_excel": False,
                },
                "cache_hit": False,
            },
        )()
    )
    engine = IntentPlannerEngine(cfg, gateway)
    plan = await engine.build_initial_plan(
        db_session,
        user_id="user-a",
        task_id="t-rank",
        instruction="Open the CRM and show the top 5 leads.",
        target_url="http://localhost:5174",
    )
    assert plan.intent.intent == "clarification_needed"
    assert plan.intent.missing_fields == ["ranking_criterion"]
    assert "Value / Amount" in (plan.intent.clarification_question or "")
    assert plan.steps == []


def test_executor_honors_rank_leads_by_value_and_intent_sort_params(test_settings, db_manager):
    executor = TaskExecutorService(
        settings=test_settings,
        session_factory=db_manager.SessionLocal,
        gateway=LLMGateway(test_settings, client=FakeGroqClient()),
        browser_manager=None,
    )
    with db_manager.SessionLocal() as db:
        task = TaskRecord(user_id="user-a", instruction="Rank those leads by Value descending and show only the top 2.")
        db.add(task)
        db.commit()
        rec = executor._persist_extraction(
            db,
            {
                "task_id": task.id,
                "user_id": "user-a",
                "instruction": task.instruction,
                "plan_dict": {"intent": {"parameters": {"sort_by": "#lead-value", "order": "desc", "limit": 2}}},
            },
            ActionStep(step_index=1, action_type=ActionType.PAGINATE_AND_EXTRACT, target="table"),
            {
                "headers": ["LEAD", "VALUE"],
                "rows": [
                    {"LEAD": "Low", "VALUE": "$12,000"},
                    {"LEAD": "High", "VALUE": "$119,000"},
                    {"LEAD": "Mid", "VALUE": "$79,000"},
                ],
                "expected_row_count": 3,
                "pagination_complete": True,
                "source_url": "http://localhost:5174/leads",
            },
        )
        assert rec.deduped_row_count == 2
        assert [r["LEAD"] for r in rec.rows_json] == ["High", "Mid"]
        assert rec.metadata_json["ranking_verified"] is True


# --- 3. Last month & explicit November 1-30, 2026 date ranges ---

def test_last_month_and_explicit_date_range_boundaries():
    # Dec 26, 2026 -> last month is Nov 1-30, 2026
    assert resolve_date_bounds(parse_date_filter_spec("last month"), reference_date=date(2026, 12, 26)) == (
        date(2026, 11, 1),
        date(2026, 11, 30),
    )
    # Year rollover: Jan 15, 2026 -> last month is Dec 1-31, 2025
    assert resolve_date_bounds(parse_date_filter_spec("last month"), reference_date=date(2026, 1, 15)) == (
        date(2025, 12, 1),
        date(2025, 12, 31),
    )

    cols = ["LEAD", "CREATED"]
    rows = [
        {"LEAD": "Before", "CREATED": "Oct 31, 2026"},
        {"LEAD": "First Day", "CREATED": "Nov 1, 2026"},
        {"LEAD": "Mid", "CREATED": "Nov 15, 2026"},
        {"LEAD": "Last Day", "CREATED": "Nov 30, 2026"},
        {"LEAD": "After", "CREATED": "Dec 1, 2026"},
    ]
    for expr in ("November 1 through November 30, 2026", "November 1-30, 2026", "2026-11-01 to 2026-11-30"):
        filtered, meta = apply_relative_date_filter(
            columns=cols, rows=rows, date_filter=expr, column_hint="CREATED", pagination_complete=True
        )
        assert [r["LEAD"] for r in filtered] == ["First Day", "Mid", "Last Day"]
        assert meta["start_date"] == "2026-11-01"
        assert meta["end_date"] == "2026-11-30"

    with pytest.raises(ValidationFailedError):
        parse_date_filter_spec("November 31, 2026 to December 1, 2026")
    with pytest.raises(ValidationFailedError):
        parse_date_filter_spec("2026-11-30 to 2026-11-01")


def test_followup_last_month_and_explicit_november_range_build_executable_plans():
    p1 = build_zcrm_followup_date_plan(
        "Open the CRM and show all leads created last month.",
        "http://localhost:5174",
    )
    assert p1 is not None
    assert p1.steps[-1].parameters["date_filter"] == "last month"

    p2 = build_zcrm_followup_date_plan(
        "There is no date picker. Filter the extracted Created column to November 1 through November 30, 2026.\n\n"
        "Conversation context:\n"
        "User: Open the CRM and show all leads created last month.\n"
        "Assistant: Which control should be used to filter leads by creation date?",
        "http://localhost:5174",
    )
    assert p2 is not None
    assert p2.steps[0].target == "http://localhost:5174/leads"
    assert p2.steps[-1].parameters["date_filter"] == "2026-11-01 to 2026-11-30"
    assert p2.steps[-1].parameters["date_column"] == "CREATED"


# --- 4. Vertex Logistics 10-row "top 3 by Value descending" + no transient preview overwrite ---

def test_executor_ranks_vertex_logistics_top_3_descending_exact_values(test_settings, db_manager):
    executor = TaskExecutorService(
        settings=test_settings,
        session_factory=db_manager.SessionLocal,
        gateway=LLMGateway(test_settings, client=FakeGroqClient()),
        browser_manager=None,
    )
    ten_rows = [
        {"LEAD": "Arjun Nair", "COMPANY": "Vertex Logistics", "VALUE": "$45,000"},
        {"LEAD": "Vikram Brooks A", "COMPANY": "Vertex Logistics", "VALUE": "$22,000"},
        {"LEAD": "Daniel Verma", "COMPANY": "Vertex Logistics", "VALUE": "$11,000"},
        {"LEAD": "Liam Desai A", "COMPANY": "Vertex Logistics", "VALUE": "$38,000"},
        {"LEAD": "Noah Kapoor", "COMPANY": "Vertex Logistics", "VALUE": "$72,000"},
        {"LEAD": "Priya Nair A", "COMPANY": "Vertex Logistics", "VALUE": "$34,000"},
        {"LEAD": "Liam Desai B", "COMPANY": "Vertex Logistics", "VALUE": "$120,000"},
        {"LEAD": "Priya Nair B", "COMPANY": "Vertex Logistics", "VALUE": "$76,000"},
        {"LEAD": "Vikram Brooks B", "COMPANY": "Vertex Logistics", "VALUE": "$14,000"},
        {"LEAD": "Aarav Nair", "COMPANY": "Vertex Logistics", "VALUE": "$73,000"},
    ]
    with db_manager.SessionLocal() as db:
        task = TaskRecord(
            user_id="user-a",
            instruction=(
                "Of those, show only the top 3 by Value descending.\n\n"
                "Conversation context:\n"
                "User: Open the CRM and find leads for company Vertex Logistics.\n"
                "Assistant: Found 10 matching records. See the results below."
            ),
        )
        db.add(task)
        db.commit()
        rec = executor._persist_extraction(
            db,
            {"task_id": task.id, "user_id": "user-a", "instruction": task.instruction, "plan_dict": {}},
            ActionStep(step_index=1, action_type=ActionType.PAGINATE_AND_EXTRACT, target="table"),
            {
                "headers": ["LEAD", "COMPANY", "VALUE"],
                "rows": ten_rows,
                "expected_row_count": 10,
                "pagination_complete": True,
                "source_url": "http://localhost:5174/leads",
            },
        )
        assert rec.raw_row_count == 10
        assert rec.deduped_row_count == 3
        assert [r["VALUE"] for r in rec.rows_json] == ["$120,000", "$76,000", "$73,000"]
        assert rec.metadata_json["ranking_verified"] is True
        assert rec.metadata_json["sort_order"] == "desc"


def test_ask_workspace_prevents_transient_rank_preview_overwrite():
    from pathlib import Path
    src = Path("frontend/src/pages/AskWorkspace.tsx").read_text(encoding="utf-8")
    assert "if (isLocalRank && decision.rank_limit && prevExt && prevExt.rows_json?.length > 0)" in src
    assert "if ((decision.action === 'rank_table' || (isLocalRank && decision.action === 'browser_task')) && rankedSummaryText)" in src
    assert "let finalRev = rev;" not in src

