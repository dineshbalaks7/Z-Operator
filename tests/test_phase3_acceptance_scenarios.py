"""Phase 3 Acceptance Scenarios (all 3 demonstrated via API with 0 LLM calls)."""

from __future__ import annotations

import io
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.core.config import Settings
from app.demo_crm.data import demo_store
from app.main import create_app
from tests.conftest import FakeGroqClient


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_customers_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["customer", "email", "subject"])
    ws.append(["Riya Verma", "riya@example.com", "Bulk inquiry 1"])
    ws.append(["Kabir Rao", "kabir@example.com", "Bulk inquiry 2"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_phase3_all_three_acceptance_scenarios_zero_llm(tmp_path):
    demo_store.reset()
    port = _find_free_port()
    settings = Settings(
        app_host="127.0.0.1",
        app_port=port,
        database_url=f"sqlite:///{tmp_path / 'p3_accept.db'}",
        storage_dir=str(tmp_path / "artifacts"),
        browser_profiles_dir=str(tmp_path / "profiles"),
        api_keys="user-a:key-a,user-b:key-b",
        require_auth=True,
        groq_api_key="gsk_mocked",
        email_transport="mock",
        whatsapp_transport="mock",
        allowed_hosts="127.0.0.1,localhost",
        browser_headless=True,
    )
    fake_llm = FakeGroqClient()
    app = create_app(settings=settings, llm_client=fake_llm)
    headers = {"X-API-Key": "key-a"}

    with TestClient(app) as client:
        # ------------------------------------------------------------------
        # Scenario 1: Automated Reporting -> Report Studio -> Approved Email
        # ------------------------------------------------------------------
        # Seed an extraction result via deterministic DB helper for speed
        from app.db.models import ExtractionResultRecord, TaskRecord

        with app.state.db_manager.SessionLocal() as db:
            task = TaskRecord(
                user_id="user-a",
                instruction="Retrieve pending enquiries",
                status="completed",
                verification_json={"verified": True},
            )
            db.add(task)
            db.commit()
            db.refresh(task)
            db.add(
                ExtractionResultRecord(
                    task_id=task.id,
                    user_id="user-a",
                    source_url=f"http://127.0.0.1:{port}/demo-crm/enquiries?status=Pending",
                    columns_json=["ID", "Customer", "Status"],
                    rows_json=[
                        {"ID": "ENQ-1001", "Customer": "Priya Nair", "Status": "Pending"},
                        {"ID": "ENQ-1003", "Customer": "Meera Iyer", "Status": "Pending"},
                    ],
                    raw_row_count=2,
                    deduped_row_count=2,
                    count_verified=True,
                )
            )
            db.commit()
            task_id = task.id

        rep_resp = client.post(
            "/api/v1/reports/from-task",
            headers=headers,
            json={"task_id": task_id, "name": "Pending Enquiries Report", "file_format": "xlsx"},
        )
        assert rep_resp.status_code == 201, rep_resp.text
        report_id = rep_resp.json()["id"]

        # Download report succeeds
        dl = client.get(f"/api/v1/reports/{report_id}/download", headers=headers)
        assert dl.status_code == 200
        # User B cannot access User A's report
        assert client.get(f"/api/v1/reports/{report_id}/download", headers={"X-API-Key": "key-b"}).status_code == 403

        # Preview -> Approve -> Send email (mock transport)
        d_prev = client.post(
            "/api/v1/deliveries/preview",
            headers=headers,
            json={
                "channel": "email",
                "recipients": ["ops@example.com"],
                "subject": "Pending CRM Report",
                "message_template": "Please find attached pending enquiries.",
                "report_id": report_id,
                "task_id": task_id,
            },
        )
        assert d_prev.status_code == 201
        d_id = d_prev.json()["id"]

        assert client.post(f"/api/v1/deliveries/{d_id}/send", headers=headers).status_code == 403
        assert client.post(f"/api/v1/deliveries/{d_id}/approve", headers=headers).status_code == 200
        sent = client.post(f"/api/v1/deliveries/{d_id}/send", headers=headers)
        assert sent.status_code == 200
        assert sent.json()["status"] == "accepted"

        # Verify credentials are never exposed by config status endpoint
        cfg = client.get("/api/v1/deliveries/config/status", headers=headers).json()
        assert "smtp_password" not in str(cfg)
        assert "access_token" not in str(cfg)

        # ------------------------------------------------------------------
        # Scenario 2: Bulk Automation (Upload -> Validate -> Preview -> Approve)
        # ------------------------------------------------------------------
        up = client.post(
            "/api/v1/uploads",
            headers=headers,
            files={
                "file": (
                    "customers.xlsx",
                    _make_customers_xlsx(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={"required_fields_json": '["customer","email","subject"]'},
        )
        assert up.status_code == 201, up.text
        upload_id = up.json()["id"]
        assert up.json()["valid_count"] == 2

        wf = client.post(
            "/api/v1/workflows",
            headers=headers,
            json={
                "name": "Demo CRM Create Customer",
                "allowed_domains": ["127.0.0.1"],
                "actions": [],
            },
        ).json()
        wf_id = wf["id"]

        batch = client.post(
            "/api/v1/bulk/batches",
            headers=headers,
            json={"upload_id": upload_id, "workflow_id": wf_id, "batch_size": 2, "concurrency": 1},
        ).json()
        b_id = batch["id"]
        assert batch["total_records"] == 2

        approved = client.post(
            f"/api/v1/bulk/batches/{b_id}/approve",
            headers=headers,
            json={"expected_scope_hash": batch["scope_hash"]},
        )
        assert approved.status_code == 200

        # ------------------------------------------------------------------
        # Scenario 3: Scheduled Monitoring -> Detect Change -> Notification
        # ------------------------------------------------------------------
        sched = client.post(
            "/api/v1/schedules",
            headers=headers,
            json={
                "workflow_id": wf_id,
                "name": "Hourly CRM Check",
                "schedule_type": "interval",
                "interval_minutes": 60,
                "timezone": "UTC",
            },
        )
        assert sched.status_code == 201, sched.text
        assert sched.json()["next_run_at"] is not None

        watcher = client.post(
            "/api/v1/watchers",
            headers=headers,
            json={
                "name": "Demo CRM Watcher",
                "target_url": f"http://127.0.0.1:{port}/demo-crm/enquiries",
                "workflow_id": wf_id,
                "key_field": "ID",
                "watch_fields": ["Status"],
            },
        ).json()
        w_id = watcher["id"]

        # Baseline
        client.post(
            f"/api/v1/watchers/{w_id}/check",
            headers=headers,
            json={"current_rows": [{"ID": "ENQ-1", "Status": "Pending"}]},
        )
        # Change detected -> notification created
        chk = client.post(
            f"/api/v1/watchers/{w_id}/check",
            headers=headers,
            json={
                "current_rows": [
                    {"ID": "ENQ-1", "Status": "Pending"},
                    {"ID": "ENQ-2", "Status": "Pending"},
                ]
            },
        ).json()
        assert chk["changed"] is True
        assert chk["notification_id"] is not None

        notifs = client.get("/api/v1/notifications?unread_only=true&category=website_change", headers=headers).json()
        assert len(notifs) == 1
        client.post(f"/api/v1/notifications/{notifs[0]['id']}/read", headers=headers)
        assert len(client.get("/api/v1/notifications?unread_only=true&category=website_change", headers=headers).json()) == 0

        # ZERO LLM calls across all 3 scenarios!
        assert len(fake_llm.calls) == 0
