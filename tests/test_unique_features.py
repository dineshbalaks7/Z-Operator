"""Tests for Proof Receipts, Revenue Leak Radar, and Telegram approvals + voice notes."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from openpyxl import load_workbook

from app.api.radar import get_revenue_leak_radar
from app.db.models import (
    ApprovalRequestRecord,
    DeliveryLogRecord,
    ExtractionResultRecord,
    TaskRecord,
)
from app.extraction.exporter import export_records_to_excel
from app.extraction.proof_receipt import build_proof_receipt, format_proof_receipt_footer
from app.productivity.delivery import approve_delivery, create_delivery_preview, execute_delivery
from app.productivity.radar import compute_radar_findings, fetch_live_radar
from app.productivity.telegram_bot import TelegramBotPoller


def test_proof_receipt_deterministic_tamper_evident_and_excel(tmp_path: Path):
    rows = [
        {"CODE": "LD-1", "STATUS": "New", "VALUE": "$50,000"},
        {"CODE": "LD-2", "STATUS": "New", "VALUE": "$75,000"},
    ]
    meta = {
        "status_filter": "New",
        "date_filter": {"raw": "last 7 days", "date_column": "CREATED", "start_date": "2026-12-22", "end_date": "2026-12-29"},
    }
    r1 = build_proof_receipt(
        source_url="https://z-crm-backend.onrender.com/api/leads",
        columns=["CODE", "STATUS", "VALUE"],
        rows=rows,
        raw_row_count=10,
        deduped_row_count=2,
        count_verified=True,
        execution_mode="zcrm_direct_api",
        metadata=meta,
    )
    r2 = build_proof_receipt(
        source_url="https://z-crm-backend.onrender.com/api/leads",
        columns=["CODE", "STATUS", "VALUE"],
        rows=rows,
        raw_row_count=10,
        deduped_row_count=2,
        count_verified=True,
        execution_mode="zcrm_direct_api",
        metadata=meta,
    )
    assert r1["sha256"] == r2["sha256"]
    assert r1["receipt_id"].startswith("PR-")
    assert "Status = New" in r1["filters_applied"]
    assert any("last 7 days" in f for f in r1["filters_applied"])

    # Tampering with 1 cell must change the SHA-256 hash
    tampered = build_proof_receipt(
        source_url="https://z-crm-backend.onrender.com/api/leads",
        columns=["CODE", "STATUS", "VALUE"],
        rows=[{"CODE": "LD-1", "STATUS": "New", "VALUE": "$50,001"}, rows[1]],
        raw_row_count=10,
        deduped_row_count=2,
        count_verified=True,
        execution_mode="zcrm_direct_api",
        metadata=meta,
    )
    assert tampered["sha256"] != r1["sha256"]

    footer = format_proof_receipt_footer(r1)
    assert r1["receipt_id"] in footer
    assert r1["short_hash"] in footer
    assert "Count Verified: Yes" in footer

    out_xlsx = tmp_path / "receipt_test.xlsx"
    export_records_to_excel(
        output_path=out_xlsx,
        columns=["CODE", "STATUS", "VALUE"],
        rows=rows,
        source_url="https://z-crm-backend.onrender.com/api/leads",
        metadata={"proof_receipt": r1},
    )
    wb = load_workbook(out_xlsx)
    ws = wb["Evidence Metadata"]
    kv = {ws.cell(row=i, column=1).value: ws.cell(row=i, column=2).value for i in range(2, ws.max_row + 1)}
    wb.close()
    assert kv["Proof Receipt ID"] == r1["receipt_id"]
    assert kv["Proof SHA-256"] == r1["sha256"]
    assert kv["Count Verified"] == "Yes"


def test_brevo_email_appends_proof_receipt_without_breaking_approval(test_settings, db_session):
    task = TaskRecord(user_id="user-a", instruction="Show new leads", status="completed")
    db_session.add(task)
    db_session.flush()
    receipt = build_proof_receipt(
        source_url="https://z-crm-backend.onrender.com/api/leads",
        columns=["CODE"],
        rows=[{"CODE": "LD-1"}],
        raw_row_count=1,
        deduped_row_count=1,
        count_verified=True,
        execution_mode="zcrm_direct_api",
    )
    db_session.add(
        ExtractionResultRecord(
            task_id=task.id,
            user_id="user-a",
            source_url="https://z-crm-backend.onrender.com/api/leads",
            columns_json=["CODE"],
            rows_json=[{"CODE": "LD-1"}],
            raw_row_count=1,
            deduped_row_count=1,
            count_verified=True,
            metadata_json={"proof_receipt": receipt},
        )
    )
    db_session.commit()

    rec = create_delivery_preview(
        db_session,
        user_id="user-a",
        channel="email",
        recipients=["founder@example.com"],
        subject="New Leads",
        message_template="Attached report.",
        task_id=task.id,
        transport_mode="brevo",
    )
    approve_delivery(db_session, delivery_id=rec.id, user_id="user-a")

    captured: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(req.content.decode("utf-8"))["textContent"]
        return httpx.Response(201, json={"messageId": "<ok>"})

    cfg = test_settings.model_copy(
        update={
            "email_transport": "brevo",
            "brevo_api_key": "xkeysib-test",
            "smtp_from_address": "sender@example.com",
        }
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        done = execute_delivery(db_session, delivery_id=rec.id, user_id="user-a", settings=cfg, http_client=client)

    assert done.status == "accepted"
    assert receipt["receipt_id"] in captured["body"]
    assert receipt["short_hash"] in captured["body"]


def test_revenue_leak_radar_computes_all_five_findings_and_guards_non_zcrm():
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    old = (now - timedelta(days=12)).isoformat()
    recent = (now - timedelta(days=2)).isoformat()

    res = compute_radar_findings(
        leads=[
            {"code": "LD-1", "name": "Stale Co", "email": "dup@example.com", "company": "Acme", "status": "New", "estimated_value": 120000, "last_contacted_at": old, "created_at": old},
            {"code": "LD-2", "name": "Fresh Co", "email": "dup@example.com", "company": "Beta", "status": "Contacted", "estimated_value": 50000, "last_contacted_at": recent, "created_at": recent},
            {"code": "LD-3", "name": "Won Co", "email": "won@example.com", "company": "Gamma", "status": "Converted", "estimated_value": 99999, "last_contacted_at": old, "created_at": old},
        ],
        enquiries=[
            {"code": "ENQ-1", "customer_name": "Urgent Corp", "company": "UC", "status": "Pending", "priority": "High", "estimated_value": 45000, "assigned_to_id": None},
            {"code": "ENQ-2", "customer_name": "Assigned Corp", "company": "AC", "status": "Pending", "priority": "High", "estimated_value": 30000, "assigned_to_id": "u1"},
        ],
        overdue_followups=[{"title": "Call Acme", "related_name": "Acme", "activity_type": "Call"}],
        quotations=[
            {"quote_number": "QT-1", "customer_name": "Old Quote", "status": "Sent", "total": 25000, "created_at": old},
            {"quote_number": "QT-2", "customer_name": "Fresh Quote", "status": "Sent", "total": 10000, "created_at": recent},
        ],
        stale_days=7,
        now=now,
    )
    ids = [f["id"] for f in res["findings"]]
    assert set(ids) == {
        "stale_high_value_leads",
        "unassigned_urgent_enquiries",
        "overdue_followups",
        "stalled_quotations",
        "duplicate_leads",
    }
    assert res["total_amount_at_risk"] == 190000.0  # 120k + 45k + 25k (Converted lead excluded!)
    assert res["findings"][0]["severity"] == "critical"

    # Non-zcrm key cleanly returns configured=False
    non_zcrm = fetch_live_radar(raw_api_key="zop-dev-key", stale_days=7)
    assert non_zcrm["configured"] is False
    api_resp = get_revenue_leak_radar(stale_days=7, user_id="default-user", raw_api_key="zop-dev-key")
    assert api_resp["configured"] is False


@pytest.mark.asyncio
async def test_telegram_radar_inline_approvals_and_voice_commands(test_settings, db_manager, monkeypatch):
    cfg = test_settings.model_copy(update={"email_transport": "mock"})
    bot = TelegramBotPoller(settings=cfg, session_factory=db_manager.SessionLocal, executor=MagicMock())
    monkeypatch.setenv("TELEGRAM_BOT_USER_ID", "user-a")
    old = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
    bot._cache = {
        "leads": [{"code": "LD-1", "name": "Stale Lead", "company": "Acme", "status": "New", "estimated_value": 150000, "last_contacted_at": old, "created_at": old}],
        "enquiries": [{"code": "ENQ-1", "customer_name": "Urgent", "company": "UC", "status": "Pending", "priority": "Urgent", "estimated_value": 20000, "assigned_to_id": None}],
        "followups": [{"title": "Missed call", "related_name": "Acme", "activity_type": "Call", "status": "Upcoming", "due_at": old}],
        "quotations": [],
    }
    radar_text, _ = bot._render_radar()
    assert "Revenue Leak Radar" in radar_text
    assert "$170,000" in radar_text

    # Seed pending delivery & approval request for user-a
    with db_manager.SessionLocal() as db:
        deliv = create_delivery_preview(
            db,
            user_id="user-a",
            channel="email",
            recipients=["founder@example.com"],
            subject="Daily Leads",
            message_template="Report attached.",
            transport_mode="mock",
        )
        task = TaskRecord(user_id="user-a", instruction="Update lead")
        db.add(task)
        db.flush()
        ap = ApprovalRequestRecord(
            task_id=task.id,
            user_id="user-a",
            step_index=0,
            action_type="click",
            risk_level="high",
            reason="Confirm submit",
            proposed_action_json={"target": "button"},
            action_hash="abcdef1234567890",
            status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        db.add(ap)
        db.commit()
        deliv_id, ap_id = deliv.id, ap.id

    bot._edit_html = AsyncMock()
    bot._send_html = AsyncMock()

    # Approve & send delivery via Telegram inline callback
    await bot._handle_approval_callback(MagicMock(), "tok", "12345", f"apv:d:y:{deliv_id}", 99)
    with db_manager.SessionLocal() as db:
        d = db.get(DeliveryLogRecord, deliv_id)
        assert d.approval_status == "approved"
        assert d.status == "accepted"
        assert d.approval_ref == "telegram:12345"

    # Reject action approval via Telegram inline callback
    await bot._handle_approval_callback(MagicMock(), "tok", "12345", f"apv:a:n:{ap_id}", 100)
    with db_manager.SessionLocal() as db:
        a = db.get(ApprovalRequestRecord, ap_id)
        assert a.status == "rejected"
        assert a.decided_by == "telegram:12345"

    # Voice note command (Sarvam STT) routes to Leak Radar!
    monkeypatch.setenv("SARVAM_API_KEY", "sarvam-test-key")
    bot._dispatch_action = AsyncMock()
    bot._send_html.reset_mock()

    def tg_sarvam_handler(req: httpx.Request) -> httpx.Response:
        if "getFile" in str(req.url):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/file_1.oga"}})
        if "/file/bot" in str(req.url):
            return httpx.Response(200, content=b"OggS-fake-audio")
        if "api.sarvam.ai" in str(req.url):
            assert req.headers.get("api-subscription-key") == "sarvam-test-key"
            assert b"audio/ogg" in req.content
            return httpx.Response(200, json={"transcript": "Show leak radar", "language_code": "en-IN"})
        raise AssertionError(f"Unexpected URL: {req.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(tg_sarvam_handler)) as client:
        await bot._handle_voice(client, "tok", "12345", {"file_id": "fid-1", "mime_type": "audio/ogg;codecs=opus"})

    bot._dispatch_action.assert_awaited_once_with(client, "tok", "12345", "crm:radar")
    assert any("Show leak radar" in str(c.args[3]) for c in bot._send_html.await_args_list)

    # Missing SARVAM_API_KEY fails gracefully
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    bot._send_html.reset_mock()
    await bot._handle_voice(MagicMock(), "tok", "12345", {"file_id": "fid-2"})
    assert any("SARVAM_API_KEY" in str(c.args[3]) for c in bot._send_html.await_args_list)
