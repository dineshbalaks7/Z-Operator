"""Comprehensive tests for the direct Z-CRM REST API read-only fast path."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from app.core.security import get_raw_api_key
from app.db.models import ActionLogRecord, ExtractionResultRecord, TaskRecord
from app.productivity import zcrm_direct


_SAMPLE_LEADS = [
    {
        "id": "l1",
        "code": "LD-2001",
        "name": "Arjun Nair",
        "email": "arjun@vertex.demo",
        "company": "Vertex Logistics",
        "source": "Website",
        "status": "New",
        "priority": "High",
        "estimated_value": 120000,
        "last_contacted_at": None,
        "created_at": "2026-12-26T10:00:00+00:00",
    },
    {
        "id": "l2",
        "code": "LD-2002",
        "name": "Priya Sharma",
        "email": "priya@vertex.demo",
        "company": "Vertex Logistics",
        "source": "Referral",
        "status": "New",
        "priority": "Medium",
        "estimated_value": 76000,
        "last_contacted_at": "2026-12-25T10:00:00+00:00",
        "created_at": "2026-12-24T10:00:00+00:00",
    },
    {
        "id": "l3",
        "code": "LD-2003",
        "name": "Rohan Verma",
        "email": "rohan@helios.demo",
        "company": "Helios FinTech",
        "source": "LinkedIn",
        "status": "Contacted",
        "priority": "High",
        "estimated_value": 73000,
        "last_contacted_at": "2026-11-10T10:00:00+00:00",
        "created_at": "2026-11-15T10:00:00+00:00",
    },
]

_SAMPLE_ENQUIRIES = [
    {
        "id": "e1",
        "code": "ENQ-1001",
        "customer_name": "Acme Corp",
        "email": "ops@acme.demo",
        "company": "Acme Corp",
        "source": "Website",
        "status": "Pending",
        "priority": "High",
        "estimated_value": 55000,
        "created_at": "2026-12-27T08:00:00+00:00",
    },
    {
        "id": "e2",
        "code": "ENQ-1002",
        "customer_name": "Beta Ltd",
        "email": "hi@beta.demo",
        "company": "Beta Ltd",
        "source": "Referral",
        "status": "Pending",
        "priority": "Low",
        "estimated_value": 15000,
        "created_at": "2026-12-20T08:00:00+00:00",
    },
]

_SAMPLE_CUSTOMERS = [
    {
        "id": "c1",
        "name": "Nova Systems",
        "email": "hello@nova.demo",
        "phone": "+91-9999999999",
        "company": "Nova Systems",
        "city": "Bengaluru",
        "industry": "SaaS",
        "priority": "High",
        "created_at": "2026-12-01T00:00:00+00:00",
    }
]

_SAMPLE_QUOTATIONS = [
    {"id": "q1", "quote_number": "QT-101", "customer_name": "Acme", "status": "Accepted", "total": 45000, "created_at": "2026-12-22T00:00:00+00:00"},
    {"id": "q2", "quote_number": "QT-102", "customer_name": "Beta", "status": "Sent", "total": 90000, "created_at": "2026-12-21T00:00:00+00:00"},
    {"id": "q3", "quote_number": "QT-103", "customer_name": "Gamma", "status": "Accepted", "total": 120000, "created_at": "2026-12-20T00:00:00+00:00"},
]

_SAMPLE_OPPORTUNITIES = [
    {"id": "o1", "title": "Cloud Expansion", "customer_name": "Acme", "stage": "Won", "expected_revenue": 250000, "probability": 100, "created_at": "2026-12-10T00:00:00+00:00"},
    {"id": "o2", "title": "Renewal", "customer_name": "Beta", "stage": "Proposal", "expected_revenue": 80000, "probability": 55, "created_at": "2026-12-12T00:00:00+00:00"},
]

_SAMPLE_FOLLOW_UPS = [
    {"id": "f1", "title": "Call Acme", "activity_type": "Call", "related_name": "Acme", "due_at": "2026-12-20T00:00:00+00:00", "status": "Upcoming", "created_at": "2026-12-15T00:00:00+00:00"},
    {"id": "f2", "title": "Demo Beta", "activity_type": "Meeting", "related_name": "Beta", "due_at": "2026-12-29T00:00:00+00:00", "status": "Completed", "created_at": "2026-12-18T00:00:00+00:00"},
]


class _FakeResp:
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._data


class _FakeHttpxClient:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, headers=None, params=None):
        assert headers and headers.get("X-API-Key", "").startswith("zcrm_")
        params = params or {}
        if url.endswith("/api/leads"):
            items = list(_SAMPLE_LEADS)
            if params.get("status"):
                items = [i for i in items if i["status"] == params["status"]]
            if params.get("priority"):
                items = [i for i in items if i["priority"] == params["priority"]]
            if params.get("q"):
                q = params["q"].lower()
                items = [i for i in items if q in i["company"].lower() or q in i["name"].lower()]
            return _FakeResp({"items": items, "total": len(items), "page": 1, "page_size": 200})
        if url.endswith("/api/enquiries"):
            items = list(_SAMPLE_ENQUIRIES)
            if params.get("status"):
                items = [i for i in items if i["status"] == params["status"]]
            if params.get("priority"):
                items = [i for i in items if i["priority"] == params["priority"]]
            return _FakeResp({"items": items, "total": len(items), "page": 1, "page_size": 200})
        if url.endswith("/api/customers"):
            return _FakeResp({"items": list(_SAMPLE_CUSTOMERS), "total": len(_SAMPLE_CUSTOMERS), "page": 1, "page_size": 200})
        if url.endswith("/api/quotations"):
            return _FakeResp(list(_SAMPLE_QUOTATIONS))
        if url.endswith("/api/opportunities"):
            return _FakeResp(list(_SAMPLE_OPPORTUNITIES))
        if url.endswith("/api/follow-ups"):
            bucket = params.get("bucket")
            items = list(_SAMPLE_FOLLOW_UPS)
            if bucket == "completed":
                items = [i for i in items if i["status"] == "Completed"]
            elif bucket == "overdue":
                items = [i for i in items if i["status"] == "Upcoming"]
            return _FakeResp(items)
        raise AssertionError(f"Unexpected URL: {url}")


def test_parse_zcrm_blocks_writes_external_urls_and_non_crm(test_settings):
    cfg = test_settings.model_copy(update={"zcrm_frontend_url": "https://z-crm-snowy.vercel.app"})
    blocked = [
        "Create a new enquiry in the CRM for Priya Sharma",
        "Add a new lead for Acme",
        "Delete lead LD-2001",
        "Send this report to founder by email",
        "Send all pending enquiries via telegram",
        "Open https://example.com and show all leads",
        "Update enquiry ENQ-1001 to Closed",
        "Upload bulk enquiries Excel file",
        "What is the weather today?",
    ]
    for instr in blocked:
        assert zcrm_direct.parse_zcrm_read_query(instr, settings=cfg) is None, f"Should skip: {instr}"

    # External explicit target_url must skip
    assert zcrm_direct.parse_zcrm_read_query(
        "Show all new leads",
        target_url="https://other-site.example.com",
        settings=cfg,
    ) is None


def test_parse_zcrm_read_queries_and_followups(test_settings):
    cfg = test_settings.model_copy(update={"zcrm_frontend_url": "https://z-crm-snowy.vercel.app"})

    s1 = zcrm_direct.parse_zcrm_read_query("Open the CRM and show all new leads", settings=cfg)
    assert s1 is not None and s1.entity == "leads" and s1.status == "New"

    s2 = zcrm_direct.parse_zcrm_read_query(
        "Of those, show only leads created in the last 7 days.\n\n"
        "Conversation context:\nUser: Open the CRM and show all new leads\nAssistant: Found 40 matching records.",
        settings=cfg,
    )
    assert s2 is not None and s2.entity == "leads" and s2.status == "New" and s2.date_filter == "last 7 days"

    s3 = zcrm_direct.parse_zcrm_read_query(
        "Of those, show only the Accepted quotations.\n\n"
        "Conversation context:\nUser: Open the CRM and show all quotations\nAssistant: Found 40 matching records.",
        settings=cfg,
    )
    assert s3 is not None and s3.entity == "quotations" and s3.status == "Accepted"

    s4 = zcrm_direct.parse_zcrm_read_query(
        "Of those, show only the top 3 by Value descending.\n\n"
        "Conversation context:\nUser: Search leads for Vertex Logistics\nAssistant: Found 10 matching records.",
        settings=cfg,
    )
    assert s4 is not None and s4.entity == "leads" and s4.search_q == "Vertex Logistics" and s4.rank_limit == 3 and s4.rank_reverse is True

    s5 = zcrm_direct.parse_zcrm_read_query("Open the CRM and show the top 5 leads", settings=cfg)
    assert s5 is not None and s5.clarification_question is not None

    s6 = zcrm_direct.parse_zcrm_read_query("Search leads for company ZZZ-NoMatch-20261226", settings=cfg)
    assert s6 is not None and s6.entity == "leads" and s6.search_q == "ZZZ-NoMatch-20261226"

    s7 = zcrm_direct.parse_zcrm_read_query(
        "Filter the previously extracted records where the Status column equals Accepted.\n\n"
        "Conversation context:\nUser: Open the CRM and show all quotations\nAssistant: Found 40 matching records.",
        settings=cfg,
    )
    assert s7 is not None and s7.entity == "quotations" and s7.column_filters == {"Status": "Accepted"}


@pytest.mark.parametrize(
    "instruction,expected_count,expected_first",
    [
        ("Open the CRM and show all new leads", 2, "LD-2001"),
        ("Open the CRM, retrieve all pending enquiries and generate an Excel report.", 2, "ENQ-1001"),
        ("Show pending high priority enquiries", 1, "ENQ-1001"),
        ("Show all customers", 1, "Nova Systems"),
        ("Open the CRM and show all quotations", 3, "QT-101"),
        ("Show only the Accepted quotations", 2, "QT-101"),
        ("Show top 1 accepted quotations by total descending", 1, "QT-103"),
        ("Show all won opportunities", 1, "Cloud Expansion"),
        ("Show all overdue follow-ups", 1, "Call Acme"),
        ("Search leads for company ZZZ-NoMatch-20261226", 0, None),
        ("Search leads for Vertex Logistics and show top 1 by value descending", 1, "LD-2001"),
    ],
)
def test_try_execute_zcrm_direct_all_entities(test_settings, db_session, monkeypatch, instruction, expected_count, expected_first):
    monkeypatch.setenv("ZCRM_API_URL", "https://z-crm-backend.onrender.com")
    monkeypatch.setenv("ZCRM_FRONTEND_URL", "https://z-crm-snowy.vercel.app")
    cfg = test_settings.model_copy(update={"zcrm_frontend_url": "https://z-crm-snowy.vercel.app"})

    task = TaskRecord(
        user_id="zcrm-admin-meridiancrm.demo",
        instruction=instruction,
        target_url="https://z-crm-snowy.vercel.app",
    )
    db_session.add(task)
    db_session.commit()

    with patch("app.productivity.zcrm_direct.httpx.Client", _FakeHttpxClient):
        handled = zcrm_direct.try_execute_zcrm_direct(
            db_session,
            task=task,
            raw_api_key="zcrm_valid_test_key",
            settings=cfg,
        )

    assert handled is True
    assert task.status == "completed"
    assert task.verification_json["verified"] is True
    assert task.verification_json["source"] == "zcrm_direct_api"

    ext = db_session.query(ExtractionResultRecord).filter_by(task_id=task.id).one()
    assert ext.deduped_row_count == expected_count
    assert ext.count_verified is True
    assert Path(ext.excel_file_path).exists()
    if expected_first is not None:
        first_val = next(iter(ext.rows_json[0].values()))
        assert first_val == expected_first

    log = db_session.query(ActionLogRecord).filter_by(task_id=task.id).one()
    assert log.action_type == "zcrm_api_extract"
    assert log.status == "success"


def test_try_execute_zcrm_direct_skips_non_zcrm_key_and_handles_ambiguous_ranking(test_settings, db_session, monkeypatch):
    monkeypatch.setenv("ZCRM_API_URL", "https://z-crm-backend.onrender.com")
    cfg = test_settings.model_copy(update={"zcrm_frontend_url": "https://z-crm-snowy.vercel.app"})

    # Non-zcrm key MUST return False (never access Z-CRM API)
    t_non_zcrm = TaskRecord(user_id="default-user", instruction="Show all new leads")
    db_session.add(t_non_zcrm)
    db_session.commit()
    assert zcrm_direct.try_execute_zcrm_direct(db_session, task=t_non_zcrm, raw_api_key="zop-dev-key", settings=cfg) is False

    # Ambiguous ranking returns needs_clarification without launching browser or hitting API
    t_amb = TaskRecord(user_id="zcrm-admin-meridiancrm.demo", instruction="Open the CRM and show the top 5 leads")
    db_session.add(t_amb)
    db_session.commit()
    assert zcrm_direct.try_execute_zcrm_direct(db_session, task=t_amb, raw_api_key="zcrm_valid_test_key", settings=cfg) is True
    assert t_amb.status == "needs_clarification"
    assert t_amb.clarification_question


def test_try_execute_zcrm_direct_date_filter_and_empty_date_fallback(test_settings, db_session, monkeypatch):
    monkeypatch.setenv("ZCRM_API_URL", "https://z-crm-backend.onrender.com")
    cfg = test_settings.model_copy(update={"zcrm_frontend_url": "https://z-crm-snowy.vercel.app"})

    # Leads from November 1-30, 2026 -> exactly LD-2003
    task = TaskRecord(
        user_id="zcrm-admin-meridiancrm.demo",
        instruction="Show leads created from November 1-30, 2026",
        target_url="https://z-crm-snowy.vercel.app",
    )
    db_session.add(task)
    db_session.commit()

    with patch("app.productivity.zcrm_direct.httpx.Client", _FakeHttpxClient):
        handled = zcrm_direct.try_execute_zcrm_direct(
            db_session,
            task=task,
            raw_api_key="zcrm_valid_test_key",
            settings=cfg,
        )
    assert handled is True
    assert task.status == "completed"
    ext = db_session.query(ExtractionResultRecord).filter_by(task_id=task.id).one()
    assert [r["CODE"] for r in ext.rows_json] == ["LD-2003"]
    assert ext.metadata_json["date_filter"]["date_filter_verified"] is True


def test_get_raw_api_key_extracts_header_or_bearer():
    from fastapi.security import HTTPAuthorizationCredentials
    assert get_raw_api_key(x_api_key=" zcrm_abc ", credentials=None) == "zcrm_abc"
    assert get_raw_api_key(x_api_key=None, credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="zcrm_xyz")) == "zcrm_xyz"
    assert get_raw_api_key(x_api_key=None, credentials=None) == ""


@pytest.mark.asyncio
async def test_two_step_ui_flow_uses_zcrm_direct_and_updates_assistant_message(test_settings, db_session, monkeypatch):
    from app.api.conversations import ConversationMessageCreateRequest, send_message
    from app.api.tasks import execute_task
    from app.db.models import ConversationMessageRecord, ConversationRecord

    monkeypatch.setenv("ZCRM_API_URL", "https://z-crm-backend.onrender.com")
    monkeypatch.setenv("ZCRM_FRONTEND_URL", "https://z-crm-snowy.vercel.app")
    cfg = test_settings.model_copy(update={"zcrm_frontend_url": "https://z-crm-snowy.vercel.app"})

    conv = ConversationRecord(user_id="zcrm-admin-meridiancrm.demo", title="UI flow")
    db_session.add(conv)
    db_session.commit()

    # Step 1: exact call AskWorkspace makes (execute_immediately=False)
    turn = await send_message(
        conversation_id=conv.id,
        payload=ConversationMessageCreateRequest(content="Open the CRM and show all new leads.", execute_immediately=False),
        user_id="zcrm-admin-meridiancrm.demo",
        raw_api_key="zcrm_valid_test_key",
        db=db_session,
        executor=None,
        settings=cfg,
    )
    assert turn.task.status == "pending"

    # Step 2: exact follow-up call AskWorkspace makes (POST /api/v1/tasks/{id}/execute)
    with patch("app.productivity.zcrm_direct.httpx.Client", _FakeHttpxClient):
        finished = await execute_task(
            task_id=turn.task.id,
            user_id="zcrm-admin-meridiancrm.demo",
            raw_api_key="zcrm_valid_test_key",
            db=db_session,
            executor=None,
            settings=cfg,
        )
    assert finished.status == "completed"
    assert finished.verification_json["source"] == "zcrm_direct_api"
    assert finished.excel_download_url == f"/api/v1/results/{turn.task.id}/excel"

    asst = db_session.query(ConversationMessageRecord).filter_by(task_id=turn.task.id, role="assistant").one()
    assert "2" in asst.content and "record" in asst.content.lower()
