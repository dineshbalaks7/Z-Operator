"""Focused regression tests for browser session reuse/ownership and local column filtering."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.api.instructions import FilterTableRowsRequest, filter_table_rows_endpoint
from app.browser.manager import BrowserSessionManager, ManagedBrowserSession
from app.core.exceptions import BrowserError, ValidationFailedError
from app.db.models import TaskRecord
from app.executor.graph import TaskExecutorService
from app.extraction.column_filter import apply_column_filters
from app.llm.gateway import LLMGateway
from app.planner.engine import build_zcrm_followup_column_plan
from app.schemas.plan import ActionStep, ActionType
from tests.conftest import FakeGroqClient


def _mock_managed_session(session_id: str, user_id: str) -> ManagedBrowserSession:
    page = MagicMock()
    page.is_closed.return_value = False
    return ManagedBrowserSession(
        session_id=session_id,
        user_id=user_id,
        headless=True,
        persistent=True,
        context=MagicMock(),
        page=page,
    )


def test_find_idle_session_reuses_needs_clarification_but_protects_busy_and_other_users(test_settings, db_session):
    bm = BrowserSessionManager(test_settings)
    bm._sessions["s-clarify"] = _mock_managed_session("s-clarify", "user-a")
    bm._sessions["s-running"] = _mock_managed_session("s-running", "user-a")
    bm._sessions["s-other"] = _mock_managed_session("s-other", "user-b")

    from app.db.models import BrowserSessionRecord
    db_session.add_all([
        BrowserSessionRecord(id="s-clarify", user_id="user-a", name="clarify", status="active"),
        BrowserSessionRecord(id="s-running", user_id="user-a", name="running", status="active"),
        BrowserSessionRecord(id="s-other", user_id="user-b", name="other", status="active"),
    ])
    db_session.commit()
    db_session.add_all([
        TaskRecord(user_id="user-a", browser_session_id="s-clarify", instruction="Q1", status="needs_clarification"),
        TaskRecord(user_id="user-a", browser_session_id="s-running", instruction="Q2", status="running"),
        TaskRecord(user_id="user-b", browser_session_id="s-other", instruction="Q3", status="completed"),
    ])
    db_session.commit()

    # user-a MUST reuse s-clarify (not blocked by needs_clarification, never s-running or s-other)
    assert bm.find_idle_session(db_session, "user-a") == "s-clarify"
    # user-b gets only their own session, never user-a's
    assert bm.find_idle_session(db_session, "user-b") == "s-other"
    # user-c gets None (never touches user-a or user-b)
    assert bm.find_idle_session(db_session, "user-c") is None


@pytest.mark.asyncio
async def test_max_sessions_error_reports_ownership_without_evicting_other_users(test_settings):
    cfg = test_settings.model_copy(update={"browser_max_sessions": 2})
    bm = BrowserSessionManager(cfg)
    bm._sessions["s-a"] = _mock_managed_session("s-a", "user-a")
    bm._sessions["s-b"] = _mock_managed_session("s-b", "user-b")

    with pytest.raises(BrowserError, match=r"your active sessions: 1, other users: 1"):
        await bm.create_or_get_session(session_id="s-new", user_id="user-a", headless=True, persistent=True)

    # Neither existing session was evicted or closed
    assert set(bm._sessions.keys()) == {"s-a", "s-b"}


def test_apply_column_filters_exact_match_and_fail_safe():
    cols = ["QUOTE", "CUSTOMER", "STATUS", "TOTAL"]
    rows = [
        {"QUOTE": "QT-1", "CUSTOMER": "Acme", "STATUS": "Accepted", "TOTAL": "$10,000"},
        {"QUOTE": "QT-2", "CUSTOMER": "Beta", "STATUS": "Sent", "TOTAL": "$20,000"},
        {"QUOTE": "QT-3", "CUSTOMER": "Gamma", "STATUS": "accepted", "TOTAL": "$30,000"},
    ]
    filtered, meta = apply_column_filters(columns=cols, rows=rows, filters={"Status": "Accepted"}, pagination_complete=True)
    assert [r["QUOTE"] for r in filtered] == ["QT-1", "QT-3"]
    assert meta["filters"] == {"STATUS": "Accepted"}
    assert meta["source_record_count"] == 3
    assert meta["matched_record_count"] == 2
    assert meta["column_filter_verified"] is True

    for bad_cols, bad_filters, pag in [
        (["QUOTE", "TOTAL"], {"Status": "Accepted"}, True),          # missing column
        (["STATUS", "STATUS_2"], {"Status": "Accepted"}, True),      # ambiguous duplicate
        (cols, {"Status": ""}, True),                                # empty value
        (cols, {}, True),                                            # empty filters
        (cols, {"Status": "Accepted"}, False),                       # incomplete pagination
    ]:
        with pytest.raises(ValidationFailedError):
            apply_column_filters(columns=bad_cols, rows=rows, filters=bad_filters, pagination_complete=pag)


def test_filter_rows_endpoint_handles_quotations_status_and_rejects_bad_column():
    res = filter_table_rows_endpoint(
        FilterTableRowsRequest(
            columns=["QUOTE", "STATUS", "TOTAL"],
            rows=[
                {"QUOTE": "QT-1", "STATUS": "Accepted", "TOTAL": "$10,000"},
                {"QUOTE": "QT-2", "STATUS": "Draft", "TOTAL": "$5,000"},
            ],
            column_filters={"Status": "Accepted"},
        ),
        user_id="user-a",
    )
    assert res.raw_row_count == 2
    assert res.deduped_row_count == 1
    assert [r["QUOTE"] for r in res.rows] == ["QT-1"]
    assert res.column_filter_meta["column_filter_verified"] is True

    with pytest.raises(HTTPException) as exc:
        filter_table_rows_endpoint(
            FilterTableRowsRequest(
                columns=["QUOTE", "TOTAL"],
                rows=[{"QUOTE": "QT-1", "TOTAL": "$10,000"}],
                column_filters={"Status": "Accepted"},
            ),
            user_id="user-a",
        )
    assert exc.value.status_code == 400


def test_quotation_followup_column_plan_recovery():
    p1 = build_zcrm_followup_column_plan(
        "Of those, show only the Accepted quotations.\n\n"
        "Conversation context:\n"
        "User: Open the CRM and show all quotations.\n"
        "Assistant: Found 40 matching records.",
        "http://localhost:5174",
    )
    assert p1 is not None
    assert p1.steps[0].target == "http://localhost:5174/quotations"
    assert p1.steps[1].parameters == {"column_filters": {"Status": "Accepted"}}

    p2 = build_zcrm_followup_column_plan(
        "There is no UI filter. Filter the previously extracted records where the Status column equals Accepted.\n\n"
        "Conversation context:\n"
        "User: Open the CRM and show all quotations.\n"
        "Assistant: Found 40 matching records.",
        "http://localhost:5174",
    )
    assert p2 is not None
    assert p2.steps[0].target == "http://localhost:5174/quotations"
    assert p2.steps[1].parameters == {"column_filters": {"Status": "Accepted"}}


def test_executor_persist_extraction_applies_column_filters(test_settings, db_manager):
    executor = TaskExecutorService(
        settings=test_settings,
        session_factory=db_manager.SessionLocal,
        gateway=LLMGateway(test_settings, client=FakeGroqClient()),
        browser_manager=None,
    )
    with db_manager.SessionLocal() as db:
        task = TaskRecord(user_id="user-a", instruction="Of those, show only the Accepted quotations.")
        db.add(task)
        db.commit()
        rec = executor._persist_extraction(
            db,
            {"task_id": task.id, "user_id": "user-a", "instruction": task.instruction, "plan_dict": {}},
            ActionStep(
                step_index=1,
                action_type=ActionType.PAGINATE_AND_EXTRACT,
                target="table",
                parameters={"column_filters": {"Status": "Accepted"}},
            ),
            {
                "headers": ["QUOTE", "STATUS"],
                "rows": [
                    {"QUOTE": "QT-1", "STATUS": "Accepted"},
                    {"QUOTE": "QT-2", "STATUS": "Sent"},
                ],
                "expected_row_count": 2,
                "pagination_complete": True,
                "source_url": "http://localhost:5174/quotations",
            },
        )
        assert rec.raw_row_count == 2
        assert rec.deduped_row_count == 1
        assert [r["QUOTE"] for r in rec.rows_json] == ["QT-1"]
        assert rec.metadata_json["column_filter"]["column_filter_verified"] is True


def test_list_sessions_and_capacity_distinguish_live_stale_and_closed(test_settings, db_session):
    from app.api.sessions import get_session_capacity, list_sessions
    from app.db.models import BrowserSessionRecord

    cfg = test_settings.model_copy(update={"browser_max_sessions": 5})
    bm = BrowserSessionManager(cfg)
    bm._sessions["s-live"] = _mock_managed_session("s-live", "user-a")
    closed_page_sess = _mock_managed_session("s-page-closed", "user-a")
    closed_page_sess.page.is_closed.return_value = True
    bm._sessions["s-page-closed"] = closed_page_sess
    bm._sessions["s-other-live"] = _mock_managed_session("s-other-live", "user-b")

    db_session.add_all([
        BrowserSessionRecord(id="s-live", user_id="user-a", name="live", status="active"),
        BrowserSessionRecord(id="s-page-closed", user_id="user-a", name="page-closed", status="active"),
        BrowserSessionRecord(id="s-stale", user_id="user-a", name="stale", status="active"),
        BrowserSessionRecord(id="s-closed", user_id="user-a", name="closed", status="closed"),
        BrowserSessionRecord(id="s-other-live", user_id="user-b", name="other-live", status="active"),
        BrowserSessionRecord(id="s-other-stale", user_id="user-b", name="other-stale", status="active"),
    ])
    db_session.commit()

    rows = list_sessions(user_id="user-a", db=db_session, browser_manager=bm)
    by_id = {r.id: r for r in rows}
    assert set(by_id.keys()) == {"s-live", "s-page-closed", "s-stale", "s-closed"}
    assert (by_id["s-live"].is_live, by_id["s-live"].runtime_state) == (True, "live")
    assert (by_id["s-page-closed"].is_live, by_id["s-page-closed"].runtime_state) == (False, "stale")
    assert (by_id["s-stale"].is_live, by_id["s-stale"].runtime_state) == (False, "stale")
    assert (by_id["s-closed"].is_live, by_id["s-closed"].runtime_state) == (False, "closed")

    cap = get_session_capacity(user_id="user-a", db=db_session, browser_manager=bm)
    assert cap.max_sessions == 5
    # Global in-memory slots occupied (s-live, s-page-closed, s-other-live) — stale DB rows NOT counted!
    assert cap.total_live_sessions == 3
    assert cap.own_live_sessions == 2
    assert cap.other_live_sessions == 1
    assert cap.available_slots == 2
    assert cap.persisted_active_count == 3
    assert cap.stale_active_count == 2
    assert cap.closed_count == 1
    assert cap.total_persisted_count == 4

    # Read-only endpoints never mutate DB rows or evict other users' live sessions
    assert set(bm._sessions.keys()) == {"s-live", "s-page-closed", "s-other-live"}
    assert db_session.get(BrowserSessionRecord, "s-stale").status == "active"


@pytest.mark.asyncio
async def test_close_stale_session_and_failed_create_do_not_leave_active_ghosts(test_settings, db_session):
    from app.api.sessions import close_session, create_session
    from app.db.models import BrowserSessionRecord
    from app.schemas.session import BrowserSessionCreate

    cfg = test_settings.model_copy(update={"browser_max_sessions": 1})
    bm = BrowserSessionManager(cfg)
    bm._sessions["s-other-live"] = _mock_managed_session("s-other-live", "user-b")

    db_session.add(BrowserSessionRecord(id="s-stale-a", user_id="user-a", name="stale-a", status="active"))
    db_session.add(BrowserSessionRecord(id="s-other-live", user_id="user-b", name="other-live", status="active"))
    db_session.commit()

    # Closing user-a's own stale record marks it closed without affecting user-b's live session
    res = await close_session(session_id="s-stale-a", user_id="user-a", db=db_session, browser_manager=bm)
    assert res.status == "closed"
    assert res.is_live is False
    assert res.runtime_state == "closed"
    assert "s-other-live" in bm._sessions
    assert db_session.get(BrowserSessionRecord, "s-other-live").status == "active"

    # When create_session hits capacity, the newly created DB record must be marked closed (no ghost active row)
    with pytest.raises(BrowserError, match=r"your active sessions: 0, other users: 1"):
        await create_session(
            payload=BrowserSessionCreate(name="blocked", headless=True, persistent=True),
            user_id="user-a",
            db=db_session,
            browser_manager=bm,
        )
    blocked = db_session.query(BrowserSessionRecord).filter_by(user_id="user-a", name="blocked").one()
    assert blocked.status == "closed"
    assert "s-other-live" in bm._sessions

