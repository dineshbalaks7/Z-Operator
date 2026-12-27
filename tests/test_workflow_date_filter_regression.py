"""Focused regression tests for relative date filter preservation on workflow promotion & replay."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.exceptions import ValidationFailedError
from app.db.models import ExtractionResultRecord, TaskRecord
from app.executor.graph import TaskExecutorService
from app.extraction.date_filter import (
    apply_relative_date_filter,
    parse_date_filter_spec,
    resolve_date_bounds,
    resolve_task_date_filter,
)
from app.llm.gateway import LLMGateway
from app.schemas.plan import ActionStep, ActionType
from app.schemas.workflow import (
    WorkflowActionStep,
    WorkflowCreateRequest,
)
from app.workflows.replay import WorkflowReplayService
from app.workflows.service import create_workflow, promote_verified_task_to_workflow
from tests.conftest import FakeGroqClient


def _sample_lead_rows():
    return [
        {"LEAD": "Future Lead", "CREATED": "Dec 27, 2026", "LAST CONTACTED": "—"},
        {"LEAD": "Today Lead", "CREATED": "Dec 26, 2026", "LAST CONTACTED": "—"},
        {"LEAD": "Two Days Ago", "CREATED": "Dec 24, 2026", "LAST CONTACTED": "—"},
        {"LEAD": "Five Days Ago", "CREATED": "Dec 21, 2026", "LAST CONTACTED": "Dec 10, 2026"},
        {"LEAD": "Exact Boundary 7d", "CREATED": "Dec 19, 2026", "LAST CONTACTED": "—"},
        {"LEAD": "Outside 8d", "CREATED": "Dec 18, 2026", "LAST CONTACTED": "Dec 25, 2026"},
        {"LEAD": "Old Lead", "CREATED": "Dec 16, 2026", "LAST CONTACTED": "Dec 24, 2026"},
    ]


def test_relative_date_boundaries_last_7_days_today_yesterday_this_week():
    ref = date(2026, 12, 26)  # Saturday
    cols = ["LEAD", "CREATED", "LAST CONTACTED"]
    rows = _sample_lead_rows()

    # last 7 days: inclusive [Dec 19, Dec 26]; excludes Dec 18 and future Dec 27; ignores LAST CONTACTED
    filtered, meta = apply_relative_date_filter(
        columns=cols, rows=rows, date_filter="last 7 days", reference_date=ref, pagination_complete=True
    )
    assert [r["LEAD"] for r in filtered] == [
        "Today Lead",
        "Two Days Ago",
        "Five Days Ago",
        "Exact Boundary 7d",
    ]
    assert meta["start_date"] == "2026-12-19"
    assert meta["end_date"] == "2026-12-26"
    assert meta["column"] == "CREATED"
    assert meta["source_record_count"] == 7
    assert meta["matched_record_count"] == 4
    assert meta["date_filter_verified"] is True

    # today / daily
    assert resolve_date_bounds(parse_date_filter_spec("daily"), reference_date=ref) == (ref, ref)
    today_rows, _ = apply_relative_date_filter(columns=cols, rows=rows, date_filter="today", reference_date=ref)
    assert [r["LEAD"] for r in today_rows] == ["Today Lead"]

    # yesterday
    y_rows, _ = apply_relative_date_filter(columns=cols, rows=rows, date_filter="yesterday", reference_date=ref)
    assert y_rows == []

    # this week (Mon Dec 21 .. Sat Dec 26 — must NOT include Dec 19!)
    w_rows, w_meta = apply_relative_date_filter(columns=cols, rows=rows, date_filter="this week", reference_date=ref)
    assert [r["LEAD"] for r in w_rows] == ["Today Lead", "Two Days Ago", "Five Days Ago"]
    assert w_meta["start_date"] == "2026-12-21"
    assert w_meta["end_date"] == "2026-12-26"


def test_rolling_window_shifts_on_later_replay_date():
    cols = ["LEAD", "CREATED"]
    rows = [
        {"LEAD": "Dec 21 Lead", "CREATED": "Dec 21, 2026"},
        {"LEAD": "Dec 24 Lead", "CREATED": "Dec 24, 2026"},
        {"LEAD": "Dec 30 Lead", "CREATED": "Dec 30, 2026"},
    ]
    # On Dec 26: Dec 21 and Dec 24 match (Dec 30 is future)
    first, _ = apply_relative_date_filter(columns=cols, rows=rows, date_filter="last 7 days", reference_date=date(2026, 12, 26))
    assert [r["LEAD"] for r in first] == ["Dec 21 Lead", "Dec 24 Lead"]

    # On Dec 30: Dec 24 and Dec 30 match (Dec 21 is now 9 days ago and excluded!)
    later, meta = apply_relative_date_filter(columns=cols, rows=rows, date_filter="last 7 days", reference_date=date(2026, 12, 30))
    assert [r["LEAD"] for r in later] == ["Dec 24 Lead", "Dec 30 Lead"]
    assert meta["start_date"] == "2026-12-23"
    assert meta["end_date"] == "2026-12-30"


@pytest.mark.parametrize(
    "columns,rows,date_filter,pagination_complete",
    [
        (["LEAD", "STATUS"], [{"LEAD": "A", "STATUS": "New"}], "last 7 days", True),  # missing date column
        (["CREATED", "CREATED_2"], [{"CREATED": "Dec 24, 2026", "CREATED_2": "Dec 25, 2026"}], "last 7 days", True),  # ambiguous
        (["LEAD", "CREATED"], [{"LEAD": "A", "CREATED": "not-a-date"}], "last 7 days", True),  # unparseable value
        (["LEAD", "CREATED"], [{"LEAD": "A", "CREATED": "—"}], "last 7 days", True),  # all rows missing date
        (["LEAD", "CREATED"], [{"LEAD": "A", "CREATED": "Dec 24, 2026"}], "last 0 days", True),  # invalid count
        (["LEAD", "CREATED"], [{"LEAD": "A", "CREATED": "Dec 24, 2026"}], "next quarter", True),  # unsupported
        (["LEAD", "CREATED"], [{"LEAD": "A", "CREATED": "Dec 24, 2026"}], "last 7 days", False),  # incomplete pagination
    ],
)
def test_date_filter_fails_safely_instead_of_broadening(columns, rows, date_filter, pagination_complete):
    with pytest.raises(ValidationFailedError):
        apply_relative_date_filter(
            columns=columns,
            rows=rows,
            date_filter=date_filter,
            reference_date=date(2026, 12, 26),
            pagination_complete=pagination_complete,
        )


def test_conflicting_date_filters_raise():
    with pytest.raises(ValidationFailedError, match="Conflicting date filters"):
        resolve_task_date_filter(
            instruction="Show leads from the last 7 days",
            intent_params={"date_range": "today"},
        )


def test_promote_verified_task_preserves_relative_date_filter(db_session):
    task = TaskRecord(
        user_id="user-a",
        instruction="Open the CRM and show all leads from the last 7 days.",
        target_url="http://localhost:5174/leads",
        status="completed",
        verification_json={"verified": True},
        plan_json={
            "intent": {
                "intent": "extract_data",
                "summary": "Show all leads from the last 7 days",
                "target_url": "http://localhost:5174/leads",
                "parameters": {"date_range": "last 7 days"},
            },
            "steps": [
                {
                    "step_index": 0,
                    "action_type": "navigate",
                    "description": "Open leads page",
                    "target": "http://localhost:5174/leads",
                    "parameters": {},
                },
                {
                    "step_index": 1,
                    "action_type": "paginate_and_extract",
                    "description": "Extract leads table",
                    "target": 'table[data-testid="leads-table"]',
                    "parameters": {},
                },
            ],
            "verification_rules": {"require_extraction": True},
        },
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    db_session.add(
        ExtractionResultRecord(
            task_id=task.id,
            user_id="user-a",
            source_url="http://localhost:5174/leads",
            columns_json=["LEAD", "CREATED"],
            rows_json=[{"LEAD": "Recent", "CREATED": "Dec 24, 2026"}],
            raw_row_count=101,
            deduped_row_count=1,
            expected_row_count=1,
            count_verified=True,
            metadata_json={"date_filter": {"column": "CREATED", "raw": "last 7 days"}},
        )
    )
    db_session.commit()

    wf = promote_verified_task_to_workflow(
        db_session,
        task_id=task.id,
        user_id="user-a",
        name="Promoted Last 7 Days Leads",
        parameterize_inputs=True,
    )
    extract_step = wf.actions_json[1]
    assert extract_step["parameters"]["date_filter"] == "last 7 days"
    assert extract_step["parameters"]["date_column"] == "CREATED"
    assert wf.postconditions_json["date_filter"] == {"kind": "last_n_days", "days": 7, "raw": "last 7 days"}


def test_promote_date_filtered_task_without_extraction_fails_safely(db_session):
    task = TaskRecord(
        user_id="user-a",
        instruction="Open the CRM and show all leads from the last 7 days.",
        target_url="http://localhost:5174/leads",
        status="completed",
        verification_json={"verified": True},
        plan_json={
            "intent": {"intent": "navigate", "parameters": {"date_range": "last 7 days"}},
            "steps": [{"step_index": 0, "action_type": "navigate", "target": "http://localhost:5174/leads"}],
            "verification_rules": {},
        },
    )
    db_session.add(task)
    db_session.commit()

    with pytest.raises(ValidationFailedError, match="no table extraction step"):
        promote_verified_task_to_workflow(db_session, task_id=task.id, user_id="user-a", name="No Extract")


def test_executor_persist_extraction_preserves_count_verified_and_records_metadata(test_settings, db_manager):
    executor = TaskExecutorService(
        settings=test_settings,
        session_factory=db_manager.SessionLocal,
        gateway=LLMGateway(test_settings, client=FakeGroqClient()),
        browser_manager=None,
    )
    with db_manager.SessionLocal() as db:
        task = TaskRecord(user_id="user-a", instruction="Show leads from the last 7 days")
        db.add(task)
        db.commit()
        state = {
            "task_id": task.id,
            "user_id": "user-a",
            "instruction": task.instruction,
            "plan_dict": {"intent": {"parameters": {"date_range": "last 7 days"}}},
        }
        step = ActionStep(step_index=1, action_type=ActionType.PAGINATE_AND_EXTRACT, target="table")
        today_str = date.today().strftime("%b %d, %Y")
        # Deliberately pass expected_row_count mismatch so count_verified=False stays False!
        rec = executor._persist_extraction(
            db,
            state,
            step,
            {
                "headers": ["LEAD", "CREATED"],
                "rows": [
                    {"LEAD": "Today", "CREATED": today_str},
                    {"LEAD": "Very Old", "CREATED": "Jan 01, 2020"},
                ],
                "expected_row_count": 5,
                "pagination_complete": True,
                "source_url": "http://localhost:5174/leads",
            },
        )
        assert rec.raw_row_count == 2
        assert rec.deduped_row_count == 1
        assert rec.count_verified is False
        assert rec.metadata_json["date_filter"]["date_filter_verified"] is True
        assert rec.metadata_json["date_filter"]["matched_record_count"] == 1


@pytest.mark.asyncio
async def test_workflow_replay_applies_relative_date_filter_and_verifies_postcondition(test_settings, db_manager, monkeypatch):
    import app.workflows.replay as replay_mod

    today_str = date.today().strftime("%b %d, %Y")
    mock_session = MagicMock()
    mock_session.last_snapshot = None
    mock_page = MagicMock()
    mock_page.url = "http://127.0.0.1:5174/leads"
    mock_session.page = mock_page
    mock_bm = MagicMock()
    mock_bm.find_idle_session.return_value = None
    mock_bm.create_or_get_session = AsyncMock(return_value=mock_session)

    async def fake_exec(session, step, **kwargs):
        if step.action_type == ActionType.NAVIGATE:
            return {"url": "http://127.0.0.1:5174/leads"}
        return {
            "headers": ["LEAD", "CREATED", "LAST CONTACTED"],
            "rows": [
                {"LEAD": "Recent Lead", "CREATED": today_str, "LAST CONTACTED": "—"},
                {"LEAD": "Old Lead", "CREATED": "Jan 01, 2020", "LAST CONTACTED": today_str},
            ],
            "expected_row_count": 2,
            "pagination_complete": True,
            "pages_visited": 1,
            "source_url": "http://127.0.0.1:5174/leads",
        }

    monkeypatch.setattr(replay_mod, "execute_browser_action", fake_exec)
    monkeypatch.setattr(replay_mod, "extract_dom_snapshot", AsyncMock(return_value=MagicMock(snapshot_hash="abc123")))
    monkeypatch.setattr(replay_mod, "enforce_no_auth_bypass", lambda snapshot: None)

    cfg = test_settings.model_copy(update={"allowed_hosts": "127.0.0.1,localhost"})
    svc = WorkflowReplayService(
        settings=cfg,
        browser_manager=mock_bm,
        gateway=LLMGateway(cfg, client=FakeGroqClient()),
    )

    with db_manager.SessionLocal() as db:
        task_src = TaskRecord(
            user_id="user-a",
            instruction="Open the CRM and show all leads from the last 7 days.",
            target_url="http://127.0.0.1:5174/leads",
            status="completed",
            verification_json={"verified": True},
            plan_json={
                "intent": {"intent": "extract_data", "parameters": {"date_range": "last 7 days"}},
                "steps": [
                    {"step_index": 0, "action_type": "navigate", "target": "http://127.0.0.1:5174/leads"},
                    {"step_index": 1, "action_type": "paginate_and_extract", "target": 'table[data-testid="leads-table"]', "parameters": {}},
                ],
                "verification_rules": {"require_extraction": True},
            },
        )
        db.add(task_src)
        db.commit()
        db.refresh(task_src)

        wf = promote_verified_task_to_workflow(
            db, task_id=task_src.id, user_id="user-a", name="Replay Last 7 Days Leads"
        )
        replay_task = await svc.execute_workflow(
            db,
            workflow_id=wf.id,
            user_id="user-a",
            params={},
            allow_self_healing=False,
        )
        assert replay_task.status == "completed", replay_task.error_message
        assert replay_task.verification_json["checks"]["date_filter_applied"] is True
        ext = db.query(ExtractionResultRecord).filter_by(task_id=replay_task.id).one()
        assert ext.raw_row_count == 2
        assert ext.deduped_row_count == 1
        assert [r["LEAD"] for r in ext.rows_json] == ["Recent Lead"]
        assert ext.metadata_json["date_filter"]["date_filter_verified"] is True


@pytest.mark.asyncio
async def test_legacy_promoted_workflow_missing_date_filter_fails_safely(test_settings, db_manager):
    cfg = test_settings.model_copy(update={"allowed_hosts": "127.0.0.1,localhost"})
    mock_bm = MagicMock()
    svc = WorkflowReplayService(
        settings=cfg,
        browser_manager=mock_bm,
        gateway=LLMGateway(cfg, client=FakeGroqClient()),
    )

    with db_manager.SessionLocal() as db:
        legacy_src = TaskRecord(
            user_id="user-a",
            instruction="Open the CRM and show all leads from the last 7 days.",
            target_url="http://127.0.0.1:5174/leads",
            status="completed",
            verification_json={"verified": True},
            plan_json={
                "intent": {"intent": "extract_data", "parameters": {"date_range": "last 7 days"}},
                "steps": [
                    {"step_index": 0, "action_type": "navigate", "target": "http://127.0.0.1:5174/leads"},
                    {"step_index": 1, "action_type": "paginate_and_extract", "target": 'table[data-testid="leads-table"]', "parameters": {}},
                ],
                "verification_rules": {"require_extraction": True},
            },
        )
        db.add(legacy_src)
        db.commit()
        db.refresh(legacy_src)

        # Simulate a workflow promoted BEFORE this fix (no date_filter in actions or postconditions)
        legacy_wf = create_workflow(
            db,
            user_id="user-a",
            source_task_id=legacy_src.id,
            payload=WorkflowCreateRequest(
                name="Skydive legacy missing filter",
                allowed_domains=["127.0.0.1"],
                actions=[
                    WorkflowActionStep(step_index=0, action_type=ActionType.NAVIGATE, target="http://127.0.0.1:5174/leads"),
                    WorkflowActionStep(step_index=1, action_type=ActionType.PAGINATE_AND_EXTRACT, target='table[data-testid="leads-table"]'),
                ],
                postconditions={"require_extraction": True},
            ),
        )

        with pytest.raises(ValidationFailedError, match="missing from the saved workflow definition"):
            await svc.execute_workflow(
                db, workflow_id=legacy_wf.id, user_id="user-a", params={}, allow_self_healing=False
            )
        # Browser must never even be launched
        mock_bm.create_or_get_session.assert_not_called()
        original_get = db.get
        db.get = lambda model, ident: None if model is TaskRecord else original_get(model, ident)
        with pytest.raises(ValidationFailedError, match="source task unavailable"):
            await svc.execute_workflow(db, workflow_id=legacy_wf.id, user_id="user-a", params={}, allow_self_healing=False)
        db.get = original_get
        legacy_src.user_id = "other-user"
        db.commit()
        with pytest.raises(ValidationFailedError, match="source task unavailable"):
            await svc.execute_workflow(db, workflow_id=legacy_wf.id, user_id="user-a", params={}, allow_self_healing=False)

def test_date_filter_rejects_mixed_missing_dates():
    with pytest.raises(ValidationFailedError, match="missing values"):
        apply_relative_date_filter(columns=["CREATED"], rows=[{"CREATED": "Dec 26, 2026"}, {"CREATED": ""}], date_filter="last 7 days", reference_date=date(2026, 12, 26), pagination_complete=True)