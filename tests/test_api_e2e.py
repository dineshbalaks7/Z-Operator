"""End-to-end API tests including Demo CRM fixture, auth, Swagger, and Excel download."""

from __future__ import annotations

import socket
import threading
import time
from io import BytesIO

import pytest
import uvicorn
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.core.config import Settings
from app.demo_crm.data import demo_store
from app.main import create_app
from tests.conftest import FakeGroqClient


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_api_auth_health_and_demo_crm_fixture(test_settings: Settings):
    app = create_app(settings=test_settings, llm_client=FakeGroqClient())
    with TestClient(app) as client:
        # Health endpoint is public
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["llm_model"] == "openai/gpt-oss-20b"
        assert h.json()["llm_provider"] == "groq"

        # Swagger UI & OpenAPI schema
        assert client.get("/docs").status_code == 200
        assert client.get("/openapi.json").status_code == 200

        # Protected endpoint requires API key
        assert client.get("/api/v1/tasks").status_code == 401
        assert client.get("/api/v1/tasks", headers={"X-API-Key": "wrong"}).status_code == 401

        # Authenticated request succeeds
        res = client.get("/api/v1/tasks", headers={"X-API-Key": "key-a"})
        assert res.status_code == 200

        # Demo CRM HTML fixture renders enquiries and supports filtering
        crm = client.get("/demo-crm/enquiries?status=Pending")
        assert crm.status_code == 200
        assert "Showing 7 total record(s)" in crm.text


@pytest.mark.asyncio
async def test_acceptance_criteria_demo_crm_pending_enquiries_excel(tmp_path):
    """Full live-browser acceptance test against local Demo CRM HTML fixture."""
    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            b = await pw.chromium.launch(headless=True)
            await b.close()
    except Exception as exc:
        pytest.skip(f"Chromium not available yet: {exc}")

    demo_store.reset()
    port = _find_free_port()
    settings = Settings(
        app_host="127.0.0.1",
        app_port=port,
        database_url=f"sqlite:///{tmp_path / 'e2e.db'}",
        storage_dir=str(tmp_path / "artifacts"),
        browser_profiles_dir=str(tmp_path / "profiles"),
        api_keys="user-a:key-a,user-b:key-b",
        require_auth=True,
        groq_api_key="gsk_mocked",
        allowed_hosts="127.0.0.1,localhost",
        browser_headless=True,
    )
    app = create_app(settings=settings, llm_client=FakeGroqClient())

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(50):
            if server.started:
                break
            time.sleep(0.1)
        assert server.started

        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/tasks",
                headers={"X-API-Key": "key-a"},
                json={
                    "instruction": "Open the demo CRM, retrieve all pending enquiries and generate an Excel report.",
                    "execute_immediately": True,
                },
            )
            assert resp.status_code == 201, resp.text
            data = resp.json()
            assert data["status"] == "completed", data
            assert data["verification_json"]["verified"] is True
            assert data["llm_usage"]["calls_used"] == 0  # Deterministic router used!
            assert data["excel_download_url"] is not None

            task_id = data["id"]

            # User B cannot access User A's task
            assert client.get(f"/api/v1/tasks/{task_id}", headers={"X-API-Key": "key-b"}).status_code == 403

            # Review evidence
            review = client.get(f"/api/v1/tasks/{task_id}/review", headers={"X-API-Key": "key-a"})
            assert review.status_code == 200
            rjson = review.json()
            assert len(rjson["extractions"]) == 1
            ext = rjson["extractions"][0]
            assert ext["deduped_row_count"] == 7
            assert ext["expected_row_count"] == 7
            assert ext["count_verified"] is True
            assert len(rjson["screenshots"]) == 1

            # Download Excel and verify all 7 pending records
            xlsx_resp = client.get(f"/api/v1/results/{task_id}/excel", headers={"X-API-Key": "key-a"})
            assert xlsx_resp.status_code == 200
            wb = load_workbook(BytesIO(xlsx_resp.content))
            ws = wb["Extracted Records"]
            assert ws.max_row == 8  # header + 7 pending enquiries
            statuses = [ws.cell(row=r, column=5).value for r in range(2, 9)]
            assert all(s == "Pending" for s in statuses)

            # Usage endpoint works
            usage = client.get("/api/v1/usage/llm", headers={"X-API-Key": "key-a"})
            assert usage.status_code == 200
    finally:
        server.should_exit = True
        thread.join(timeout=5)
