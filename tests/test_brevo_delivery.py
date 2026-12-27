"""Tests for Brevo HTTPS email delivery adapter and SMTP error diagnostics."""

from __future__ import annotations

import base64
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.api.productivity import delivery_config_status
from app.core.config import Settings
from app.core.exceptions import PolicyViolationError
from app.db.models import ReportRecord
from app.productivity.delivery import approve_delivery, create_delivery_preview, execute_delivery


def test_settings_allows_brevo_and_rejects_unknown_transport():
    cfg = Settings(email_transport="brevo", brevo_api_key="xkeysib-test", smtp_from_address="sender@example.com")
    assert cfg.email_transport == "brevo"
    status = delivery_config_status(user_id="u1", settings=cfg)
    assert status["email"]["transport"] == "brevo"
    assert status["email"]["brevo_configured"] is True
    assert "xkeysib-test" not in str(status)

    with pytest.raises(ValidationError):
        Settings(email_transport="sendgrid")


def test_brevo_delivery_sends_payload_and_attachment(test_settings, db_session, tmp_path: Path):
    xlsx_path = tmp_path / "leads.xlsx"
    xlsx_path.write_bytes(b"PK\x03\x04dummy-xlsx")

    report = ReportRecord(
        user_id="user-a",
        name="New Leads",
        file_format="xlsx",
        file_path=str(xlsx_path),
        record_count=2,
        columns_json=["LEAD"],
        summary_json={},
    )
    db_session.add(report)
    db_session.commit()

    cfg = test_settings.model_copy(
        update={
            "email_transport": "brevo",
            "brevo_api_key": "xkeysib-secret-key",
            "brevo_sender_name": "Z-Operator",
            "smtp_from_address": "founder@example.com",
        }
    )

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("api-key")
        captured["json"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(201, json={"messageId": "<brevo-msg-123>"})

    rec = create_delivery_preview(
        db_session,
        user_id="user-a",
        channel="email",
        recipients=["to@example.com"],
        cc=["cc@example.com"],
        bcc=["bcc@example.com"],
        subject="New Leads Report",
        message_template="Please find the attached Excel report.",
        report_id=report.id,
        transport_mode="brevo",
    )
    approve_delivery(db_session, delivery_id=rec.id, user_id="user-a")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        done = execute_delivery(
            db_session,
            delivery_id=rec.id,
            user_id="user-a",
            settings=cfg,
            http_client=client,
        )

    assert done.status == "accepted"
    assert done.provider_response_id == "<brevo-msg-123>"
    assert captured["url"] == "https://api.brevo.com/v3/smtp/email"
    assert captured["api_key"] == "xkeysib-secret-key"
    assert captured["json"]["sender"] == {"name": "Z-Operator", "email": "founder@example.com"}
    assert captured["json"]["to"] == [{"email": "to@example.com"}]
    assert captured["json"]["cc"] == [{"email": "cc@example.com"}]
    assert captured["json"]["bcc"] == [{"email": "bcc@example.com"}]
    assert captured["json"]["subject"] == "New Leads Report"
    assert captured["json"]["textContent"] == "Please find the attached Excel report."
    assert captured["json"]["attachment"][0]["name"] == "leads.xlsx"
    assert base64.b64decode(captured["json"]["attachment"][0]["content"]) == b"PK\x03\x04dummy-xlsx"
    assert len(done.provider_responses_json) == 3


def test_brevo_missing_key_and_http_error_handling(test_settings, db_session):
    cfg_missing = test_settings.model_copy(
        update={
            "email_transport": "brevo",
            "brevo_api_key": "",
            "smtp_from_address": "founder@example.com",
        }
    )
    rec = create_delivery_preview(
        db_session,
        user_id="user-a",
        channel="email",
        recipients=["to@example.com"],
        subject="Test",
        message_template="Hi",
        transport_mode="brevo",
    )
    approve_delivery(db_session, delivery_id=rec.id, user_id="user-a")
    with pytest.raises(PolicyViolationError, match="BREVO_API_KEY"):
        execute_delivery(db_session, delivery_id=rec.id, user_id="user-a", settings=cfg_missing)

    cfg_ok = cfg_missing.model_copy(update={"brevo_api_key": "xkeysib-bad"})
    rec2 = create_delivery_preview(
        db_session,
        user_id="user-a",
        channel="email",
        recipients=["to@example.com"],
        subject="Test 401",
        message_template="Hi",
        transport_mode="brevo",
    )
    approve_delivery(db_session, delivery_id=rec2.id, user_id="user-a")
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401, json={"message": "Key not found"}))) as client:
        done2 = execute_delivery(db_session, delivery_id=rec2.id, user_id="user-a", settings=cfg_ok, http_client=client)
    assert done2.status == "failed"
    assert "401" in (done2.failure_reason or "")
