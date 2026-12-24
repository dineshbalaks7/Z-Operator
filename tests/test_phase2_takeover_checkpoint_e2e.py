"""Phase 2 tests: Takeover, Checkpoint Resume (no duplicate side effects), and Live E2E Replay."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.browser.manager import BrowserSessionManager
from app.core.config import Settings
from app.core.exceptions import PolicyViolationError
from app.db.models import TaskRecord
from app.demo_crm.data import demo_store
from app.executor.checkpoints import prepare_safe_resume, save_checkpoint
from app.executor.takeover import pause_for_takeover, resume_from_takeover
from app.main import create_app
from tests.conftest import FakeGroqClient


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.asyncio
async def test_takeover_pause_and_resume(test_settings: Settings, db_session):
    task = TaskRecord(user_id="user-a", instruction="Login task", status="running")
    db_session.add(task)
    db_session.commit()
    mgr = BrowserSessionManager(test_settings)

    t_paused = await pause_for_takeover(
        db_session,
        task_id=task.id,
        user_id="user-a",
        reason="Manual MFA login required",
        browser_manager=mgr,
    )
    assert t_paused.status == "active"
    db_session.refresh(task)
    assert task.status == "manual_takeover"

    t_resumed = await resume_from_takeover(
        db_session,
        task_id=task.id,
        user_id="user-a",
        browser_manager=mgr,
        notes="Completed login",
    )
    assert t_resumed.status == "resumed"
    db_session.refresh(task)
    assert task.status == "paused"


def test_checkpoint_resume_prevents_duplicate_side_effects(db_session):
    task = TaskRecord(user_id="user-a", instruction="Multi-step task", status="paused")
    db_session.add(task)
    db_session.commit()

    # Step 0 verified completed with side effect
    save_checkpoint(
        db_session,
        task_id=task.id,
        user_id="user-a",
        step_index=0,
        node="execute",
        page_url="http://127.0.0.1:8000/demo-crm",
        side_effect_status="completed",
        idempotency_key="idem-step-0",
        verified=True,
    )
    plan = prepare_safe_resume(db_session, task_id=task.id, user_id="user-a")
    assert plan["resume_from_step"] == 1
    assert "idem-step-0" in plan["completed_side_effect_keys"]

    # Step 1 has UNCERTAIN side effect -> MUST block automatic retry!
    save_checkpoint(
        db_session,
        task_id=task.id,
        user_id="user-a",
        step_index=1,
        node="execute",
        side_effect_status="uncertain",
        verified=False,
    )
    with pytest.raises(PolicyViolationError):
        prepare_safe_resume(db_session, task_id=task.id, user_id="user-a")


@pytest.mark.asyncio
async def test_phase2_e2e_teach_zero_llm_replay_and_self_healing(tmp_path):
    """Live Chromium E2E: Teach -> Zero-LLM Replay (v1) -> Self-Healing Replay (v2) -> Historical Replay."""
    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            b = await pw.chromium.launch(headless=True)
            await b.close()
    except Exception as exc:
        pytest.skip(f"Chromium not available: {exc}")

    demo_store.reset()
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    settings = Settings(
        app_host="127.0.0.1",
        app_port=port,
        database_url=f"sqlite:///{tmp_path / 'p2_e2e.db'}",
        storage_dir=str(tmp_path / "artifacts"),
        browser_profiles_dir=str(tmp_path / "profiles"),
        api_keys="user-a:key-a,user-b:key-b",
        require_auth=True,
        groq_api_key="gsk_mocked",
        allowed_hosts="127.0.0.1,localhost",
        browser_headless=True,
    )
    fake_llm = FakeGroqClient()
    app = create_app(settings=settings, llm_client=fake_llm)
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

        headers = {"X-API-Key": "key-a"}
        with TestClient(app) as client:
            # 1. Teach Mode: record filtering Pending enquiries & save workflow (0 LLM calls)
            rec = client.post(
                "/api/v1/teach/recordings",
                headers=headers,
                json={"name": "Demo CRM Filter", "start_url": f"{base_url}/demo-crm/enquiries"},
            ).json()
            rid = rec["id"]

            client.post(
                f"/api/v1/teach/recordings/{rid}/events",
                headers=headers,
                json={
                    "event_type": "select",
                    "url": f"{base_url}/demo-crm/enquiries",
                    "selector": "#status-filter",
                    "label": "Status Filter",
                    "role": "combobox",
                    "accessible_name": "Status Filter",
                    "value": "Pending",
                },
            )
            client.post(
                f"/api/v1/teach/recordings/{rid}/events",
                headers=headers,
                json={
                    "event_type": "click",
                    "url": f"{base_url}/demo-crm/enquiries",
                    "selector": "#apply-filter",
                    "label": "Apply Filter",
                    "role": "button",
                    "accessible_name": "Apply Filter",
                },
            )
            client.post(f"/api/v1/teach/recordings/{rid}/stop", headers=headers)
            wf = client.post(
                f"/api/v1/teach/recordings/{rid}/save",
                headers=headers,
                json={"name": "Demo CRM Filter WF", "parameterize_inputs": True},
            ).json()
            wf_id = wf["id"]
            assert len(fake_llm.calls) == 0

            # 2. Zero-LLM Replay on compatible v1 page
            run1 = client.post(
                f"/api/v1/workflows/{wf_id}/execute",
                headers=headers,
                json={"params": {}},
            )
            assert run1.status_code == 200, run1.text
            t1 = run1.json()
            assert t1["status"] == "completed", t1
            assert t1["llm_usage"]["calls_used"] == 0
            assert len(fake_llm.calls) == 0

            # 3. Historical Evidence Replay (never re-executes browser)
            replay = client.get(f"/api/v1/evidence/{t1['id']}/replay", headers=headers).json()
            assert replay["mode"] == "historical_replay"
            assert replay["re_executed"] is False
            assert len(replay["timeline"]) >= 3

            # 4. Self-Healing Replay on ?variant=v2 (element IDs renamed!) -> still 0 LLM calls!
            updated_actions = list(wf["actions_json"])
            updated_actions[0]["target"] = f"{base_url}/demo-crm/enquiries?variant=v2"
            client.put(
                f"/api/v1/workflows/{wf_id}",
                headers=headers,
                json={"actions": updated_actions, "change_note": "Point to v2 layout"},
            )
            run2 = client.post(
                f"/api/v1/workflows/{wf_id}/execute",
                headers=headers,
                json={"params": {}, "allow_self_healing": True},
            )
            assert run2.status_code == 200, run2.text
            t2 = run2.json()
            assert t2["status"] == "completed", t2
            assert t2["llm_usage"]["calls_used"] == 0
            assert len(fake_llm.calls) == 0

            # Verify recovery stats & promoted locator proposals!
            stats = client.get("/api/v1/recovery/stats", headers=headers).json()
            assert stats["deterministic_recovered"] >= 1
            assert stats["promoted_proposals"] >= 1

            # Hidden DOM prompt-injection fixture is served properly
            inj = client.get("/demo-crm/injection-test")
            assert inj.status_code == 200
    finally:
        server.should_exit = True
        thread.join(timeout=5)
