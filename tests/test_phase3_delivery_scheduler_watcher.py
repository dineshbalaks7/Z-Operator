"""Phase 3 tests: Email/WhatsApp Delivery, Scheduler, Website Watcher & Notifications."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.core.exceptions import AuthorizationError, PolicyViolationError, ValidationFailedError
from app.productivity.delivery import approve_delivery, create_delivery_preview, execute_delivery
from app.productivity.notifications import emit_notification
from app.productivity.report_studio import generate_report
from app.productivity.scheduler import (
    claim_schedule_occurrence,
    compute_next_run_at,
    create_schedule,
    finish_schedule_occurrence,
)
from app.productivity.watcher import evaluate_watcher_update
from app.db.models import WatcherRecord
from app.schemas.plan import RiskLevel
from app.schemas.workflow import WorkflowCreateRequest
from app.workflows.service import create_workflow


def test_email_and_whatsapp_delivery_approval_dedup_and_isolation(test_settings, db_session, tmp_path: Path):
    rep = generate_report(
        db_session,
        user_id="user-a",
        storage_dir=tmp_path,
        name="Daily Enquiries",
        rows=[{"ID": "ENQ-1", "Status": "Pending"}],
        file_format="xlsx",
    )

    # Invalid email rejected
    with pytest.raises(ValidationFailedError):
        create_delivery_preview(
            db_session,
            user_id="user-a",
            channel="email",
            recipients=["not-an-email"],
            subject="Report",
            message_template="See attached",
            report_id=rep.id,
        )

    d1 = create_delivery_preview(
        db_session,
        user_id="user-a",
        channel="email",
        recipients=["manager@example.com"],
        subject="Daily Report {{date}}",
        message_template="Attached {{count}} pending enquiries.",
        template_vars={"date": "2026-12-23", "count": 7},
        report_id=rep.id,
    )
    assert d1.subject == "Daily Report 2026-12-23"
    assert d1.approval_status == "pending"

    # Cross-user access blocked
    with pytest.raises(AuthorizationError):
        approve_delivery(db_session, delivery_id=d1.id, user_id="user-b")

    # Cannot send without approval
    with pytest.raises(PolicyViolationError):
        execute_delivery(db_session, delivery_id=d1.id, user_id="user-a", settings=test_settings)

    approve_delivery(db_session, delivery_id=d1.id, user_id="user-a")
    sent = execute_delivery(
        db_session,
        delivery_id=d1.id,
        user_id="user-a",
        settings=test_settings,
        mock_email_sender=lambda rec, path: "mock-msg-001",
    )
    # Explicit status: accepted (distinct from confirmed recipient delivery)
    assert sent.status == "accepted"
    assert sent.provider_response_id == "mock-msg-001"

    # Duplicate delivery MUST be blocked!
    d2 = create_delivery_preview(
        db_session,
        user_id="user-a",
        channel="email",
        recipients=["manager@example.com"],
        subject="Daily Report {{date}}",
        message_template="Attached {{count}} pending enquiries.",
        template_vars={"date": "2026-12-23", "count": 7},
        report_id=rep.id,
    )
    approve_delivery(db_session, delivery_id=d2.id, user_id="user-a")
    with pytest.raises(PolicyViolationError):
        execute_delivery(db_session, delivery_id=d2.id, user_id="user-a", settings=test_settings)

    # Mock WhatsApp delivery
    wa = create_delivery_preview(
        db_session,
        user_id="user-a",
        channel="whatsapp",
        recipients=["+919876543210"],
        message_template="Pending enquiries ready.",
        report_id=rep.id,
    )
    approve_delivery(db_session, delivery_id=wa.id, user_id="user-a")
    wa_sent = execute_delivery(
        db_session,
        delivery_id=wa.id,
        user_id="user-a",
        settings=test_settings,
        mock_whatsapp_sender=lambda rec, path: "wa-mock-001",
    )
    assert wa_sent.status == "accepted"
    assert wa_sent.transport_mode == "mock"


def test_scheduler_timezone_and_overlap_duplicate_prevention(db_session):
    nxt = compute_next_run_at(
        schedule_type="daily",
        tz_name="Asia/Kolkata",
        hour=9,
        minute=30,
        now_utc=datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc),
    )
    # 09:30 IST = 04:00 UTC
    assert nxt.hour == 4 and nxt.minute == 0

    wf_high = create_workflow(
        db_session,
        user_id="user-a",
        payload=WorkflowCreateRequest(name="High Risk WF", risk_level=RiskLevel.HIGH, actions=[]),
    )
    # High-risk recurring workflow requires explicit recurring auth
    with pytest.raises(PolicyViolationError):
        create_schedule(
            db_session,
            user_id="user-a",
            workflow_id=wf_high.id,
            name="Daily High Risk",
            schedule_type="daily",
            authorize_recurring=False,
        )

    sched = create_schedule(
        db_session,
        user_id="user-a",
        workflow_id=wf_high.id,
        name="Daily High Risk Auth",
        schedule_type="daily",
        authorize_recurring=True,
    )

    run = claim_schedule_occurrence(db_session, schedule=sched, occurrence_key="2026-12-23T09:00")
    # Overlapping execution MUST be blocked
    with pytest.raises(PolicyViolationError):
        claim_schedule_occurrence(db_session, schedule=sched, occurrence_key="2026-12-23T09:01")

    finish_schedule_occurrence(db_session, schedule=sched, run=run, status="completed", task_id="t-1")
    # Duplicate occurrence claim (second worker) MUST be blocked
    with pytest.raises(PolicyViolationError):
        claim_schedule_occurrence(db_session, schedule=sched, occurrence_key="2026-12-23T09:00")


def test_watcher_change_detection_and_notification_deduplication(db_session):
    watcher = WatcherRecord(
        user_id="user-a",
        name="Pending Enquiries Watch",
        target_url="http://127.0.0.1:8000/demo-crm/enquiries",
        key_field="ID",
        watch_fields_json=["Status"],
        ignore_fields_json=["CheckedAt"],
        threshold_count_delta=1,
    )
    db_session.add(watcher)
    db_session.commit()

    # Baseline snapshot -> no notification
    base = evaluate_watcher_update(
        db_session,
        watcher_id=watcher.id,
        user_id="user-a",
        current_rows=[{"ID": "ENQ-1", "Status": "Pending", "CheckedAt": "10:00"}],
    )
    assert base["is_baseline"] is True
    assert base["notification_id"] is None

    # Cosmetic ignored field changed -> NO notification!
    cosmetic = evaluate_watcher_update(
        db_session,
        watcher_id=watcher.id,
        user_id="user-a",
        current_rows=[{"ID": "ENQ-1", "Status": "Pending", "CheckedAt": "10:05"}],
    )
    assert cosmetic["changed"] is False
    assert cosmetic["notification_id"] is None

    # Meaningful change (new record + status change) -> triggers notification!
    changed = evaluate_watcher_update(
        db_session,
        watcher_id=watcher.id,
        user_id="user-a",
        current_rows=[
            {"ID": "ENQ-1", "Status": "Resolved", "CheckedAt": "10:10"},
            {"ID": "ENQ-2", "Status": "Pending", "CheckedAt": "10:10"},
        ],
    )
    assert changed["changed"] is True
    assert changed["notification_id"] is not None
    assert "ENQ-2" in changed["added_keys"]

    # Notification deduplication
    n1 = emit_notification(
        db_session, user_id="user-a", category="task_done", title="Done", message="OK", dedup_window_seconds=300
    )
    n2 = emit_notification(
        db_session, user_id="user-a", category="task_done", title="Done", message="OK", dedup_window_seconds=300
    )
    assert n1 is not None and n2 is None
