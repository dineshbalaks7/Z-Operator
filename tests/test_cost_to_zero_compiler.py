"""Tests for the Cost-to-Zero Compiler (Chat -> Instant Zero-AI Skill)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import get_raw_api_key
from app.db.models import ExtractionResultRecord, TaskRecord, WorkflowRecord
from app.main import create_app
from app.workflows.compiler import (
    normalize_prompt,
    prompt_fingerprint,
    strip_conversation_context,
)


_SAMPLE_ENQUIRIES = [
    {
        "id": "e1",
        "code": "ENQ-101",
        "customer_name": "Acme Corp",
        "email": "ops@acme.demo",
        "company": "Acme Corp",
        "source": "Website",
        "status": "Pending",
        "priority": "High",
        "estimated_value": 55000,
        "created_at": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
    },
    {
        "id": "e2",
        "code": "ENQ-102",
        "customer_name": "Beta Ltd",
        "email": "hi@beta.demo",
        "company": "Beta Ltd",
        "source": "Referral",
        "status": "Pending",
        "priority": "Low",
        "estimated_value": 15000,
        "created_at": (datetime.now(timezone.utc) - timedelta(days=20)).isoformat(),
    },
]


class _FakeResp:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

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
        assert headers and headers.get("X-API-Key") == "zcrm_test_key"
        items = list(_SAMPLE_ENQUIRIES)
        if params and params.get("status"):
            items = [i for i in items if i["status"].lower() == params["status"].lower()]
        return _FakeResp({"items": items, "total": len(items)})


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZCRM_API_URL", "http://zcrm.test")
    monkeypatch.setenv("ZCRM_FRONTEND_URL", "http://zcrm-ui.test")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'compiler.db'}",
        database_url_unpooled="",
        storage_dir=str(tmp_path / "artifacts"),
        browser_profiles_dir=str(tmp_path / "profiles"),
        api_keys="zcrm-user-a:zcrm_test_key,zcrm-user-b:zcrm_other_key",
        allowed_hosts="127.0.0.1,localhost,testserver,zcrm.test,zcrm-ui.test",
        scheduler_enabled=False,
        email_transport="mock",
        whatsapp_transport="mock",
        groq_api_key="",
        zcrm_frontend_url="http://zcrm-ui.test",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        yield client, app.state.db_manager.SessionLocal, settings


_H_A = {"X-API-Key": "zcrm_test_key"}
_H_B = {"X-API-Key": "zcrm_other_key"}


def _seed_task(
    db,
    *,
    user_id: str = "zcrm-user-a",
    instruction: str,
    target_url: str = "http://zcrm-ui.test/enquiries",
    planner_source: str = "llm",
    steps: list | None = None,
    llm_calls: int = 2,
    llm_tokens: int = 2800,
    duration_s: float = 18.5,
    verified: bool = True,
    status: str = "completed",
) -> TaskRecord:
    now = datetime.now(timezone.utc)
    if steps is None:
        steps = [
            {"step_index": 0, "action_type": "navigate", "target": target_url, "description": "Open CRM"},
            {"step_index": 1, "action_type": "extract_table", "description": "Extract table"},
        ]
    task = TaskRecord(
        user_id=user_id,
        instruction=instruction,
        target_url=target_url,
        status=status,
        llm_calls_used=llm_calls,
        llm_tokens_used=llm_tokens,
        plan_json={"planner_source": planner_source, "steps": steps},
        verification_json={"verified": verified, "checks": {"extraction_present": verified}},
        started_at=now - timedelta(seconds=duration_s),
        completed_at=now,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def test_normalization_preserves_filters_and_strips_context():
    p1 = "Please open the CRM, retrieve all pending enquiries and generate an Excel report."
    p2 = "open the crm retrieve all pending enquiries and generate an excel report\n\nConversation context:\nUser: hi"
    assert strip_conversation_context(p2) == "open the crm retrieve all pending enquiries and generate an excel report"
    assert normalize_prompt(p1) == normalize_prompt(p2)
    assert prompt_fingerprint(p1) == prompt_fingerprint(p2)

    # Distinct filters, dates, and limits MUST never collide!
    assert prompt_fingerprint("show leads from the last 7 days") != prompt_fingerprint("show leads from the last 30 days")
    assert prompt_fingerprint("show pending enquiries") != prompt_fingerprint("show qualified enquiries")
    assert prompt_fingerprint("top 3 leads by value") != prompt_fingerprint("top 5 leads by value")


def test_detect_repeated_prompts_ownership_and_filtering(env):
    client, SessionLocal, _ = env
    with SessionLocal() as db:
        # User A asks same Z-CRM query twice (once with polite filler + context).
        _seed_task(
            db,
            instruction="Open the CRM and show all pending enquiries.",
            llm_calls=2,
            llm_tokens=3000,
            duration_s=19.0,
        )
        _seed_task(
            db,
            instruction="Please open the CRM and show all pending enquiries\n\nConversation context:\nUser: earlier",
            llm_calls=1,
            llm_tokens=2000,
            duration_s=17.0,
        )
        # Non-Z-CRM browser task repeated twice -> browser_replay candidate.
        _seed_task(
            db,
            instruction="Open vendor portal and export invoices.",
            target_url="http://127.0.0.1:9000/invoices",
            steps=[
                {"step_index": 0, "action_type": "navigate", "target": "http://127.0.0.1:9000/invoices"},
                {"step_index": 1, "action_type": "extract_table"},
            ],
        )
        _seed_task(
            db,
            instruction="Open vendor portal and export invoices",
            target_url="http://127.0.0.1:9000/invoices",
            steps=[
                {"step_index": 0, "action_type": "navigate", "target": "http://127.0.0.1:9000/invoices"},
                {"step_index": 1, "action_type": "extract_table"},
            ],
        )
        # Contextual follow-up repeated twice -> MUST NOT appear as a skill suggestion.
        _seed_task(db, instruction="Of those, show only the top 3 by Value descending.")
        _seed_task(db, instruction="Of those, show only the top 3 by Value descending")
        # Failed task repeated twice -> MUST NOT appear.
        _seed_task(db, instruction="Open CRM and crash test", status="failed", verified=False)
        _seed_task(db, instruction="Open CRM and crash test", status="failed", verified=False)
        # User B's task must never leak into User A's suggestions.
        _seed_task(db, user_id="zcrm-user-b", instruction="Open the CRM and show all customers.")
        _seed_task(db, user_id="zcrm-user-b", instruction="Open the CRM and show all customers.")

    res_a = client.get("/api/v1/compiler/suggestions", headers=_H_A)
    assert res_a.status_code == 200
    sugs_a = res_a.json()
    names = {s["canonical_prompt"] for s in sugs_a}
    assert len(sugs_a) == 2

    zcrm_sug = next(s for s in sugs_a if s["can_upgrade_to_api"])
    assert zcrm_sug["target_mode"] == "zcrm_direct_api"
    assert zcrm_sug["upgraded_from_browser"] is True
    assert zcrm_sug["repeat_count"] == 2
    assert zcrm_sug["baseline_tokens"] == 2500
    assert zcrm_sug["baseline_source"] == "observed"
    assert "0 LLM tokens · 100% deterministic" in zcrm_sug["savings_preview_label"]

    browser_sug = next(s for s in sugs_a if not s["can_upgrade_to_api"])
    assert browser_sug["target_mode"] == "browser_replay"
    assert "Open vendor portal" in browser_sug["canonical_prompt"]
    assert all("customers" not in p.lower() for p in names)

    res_b = client.get("/api/v1/compiler/suggestions", headers=_H_B)
    assert res_b.status_code == 200
    assert len(res_b.json()) == 1
    assert "customers" in res_b.json()[0]["canonical_prompt"].lower()


def test_compile_upgrades_to_api_and_executes_zero_tokens_with_savings(env):
    client, SessionLocal, _ = env
    with SessionLocal() as db:
        t1 = _seed_task(
            db,
            instruction="Open the CRM and show all pending enquiries from the last 7 days.",
            llm_calls=2,
            llm_tokens=3000,
            duration_s=18.5,
        )
        t2 = _seed_task(
            db,
            instruction="Open the CRM and show all pending enquiries from the last 7 days.",
            llm_calls=2,
            llm_tokens=3000,
            duration_s=18.5,
        )
        task_id = t2.id
        # Also test compiling a zcrm_direct task (steps contain non-ActionType 'zcrm_api_extract').
        t_direct = _seed_task(
            db,
            instruction="Open the CRM and show all customers.",
            planner_source="zcrm_direct",
            steps=[{"step_index": 0, "action_type": "zcrm_api_extract", "target": "http://zcrm.test/api/customers"}],
            llm_calls=0,
            llm_tokens=0,
            duration_s=0.4,
        )
        direct_task_id = t_direct.id

    # Compile browser task -> upgraded to zcrm_direct_api with date filter preserved!
    c_res = client.post(
        "/api/v1/compiler/compile",
        headers=_H_A,
        json={"task_id": task_id, "upgrade_to_api": True},
    )
    assert c_res.status_code == 201
    wf = c_res.json()
    assert wf["compiler"]["compiled"] is True
    assert wf["compiler"]["mode"] == "zcrm_direct_api"
    assert wf["compiler"]["upgraded_from_browser"] is True
    assert wf["postconditions_json"]["date_filter"]["raw"].lower() == "last 7 days"

    # Idempotent re-compile returns same skill.
    c_res_2 = client.post("/api/v1/compiler/compile", headers=_H_A, json={"task_id": task_id})
    assert c_res_2.status_code == 201
    assert c_res_2.json()["id"] == wf["id"]

    # Compiling zcrm_direct task succeeds cleanly without ActionType ValidationError!
    cd_res = client.post("/api/v1/compiler/compile", headers=_H_A, json={"task_id": direct_task_id})
    assert cd_res.status_code == 201
    assert cd_res.json()["compiler"]["mode"] == "zcrm_direct_api"
    assert cd_res.json()["actions_json"] == []

    # Compiled prompt no longer appears in suggestions.
    assert client.get("/api/v1/compiler/suggestions", headers=_H_A).json() == []

    # Match endpoint resolves polite variant with 0 LLM calls.
    m_res = client.post(
        "/api/v1/compiler/match",
        headers=_H_A,
        json={"message": "Please open the CRM and show all pending enquiries from the last 7 days!"},
    )
    assert m_res.status_code == 200
    assert m_res.json()["matched"] is True
    assert m_res.json()["workflow"]["id"] == wf["id"]

    # Follow-up must NOT match.
    m_fu = client.post(
        "/api/v1/compiler/match",
        headers=_H_A,
        json={"message": "Of those, show only the top 3 by Value descending"},
    )
    assert m_fu.status_code == 200
    assert m_fu.json()["matched"] is False

    # Execute compiled skill directly via Z-CRM REST API across BOTH /workflows/{id}/execute
    # AND 2-step Z-Ask flow (/conversations/{id}/messages -> /tasks/{id}/execute).
    with patch("app.productivity.zcrm_direct.httpx.Client", _FakeHttpxClient):
        exec_wf = client.post(f"/api/v1/workflows/{wf['id']}/execute", headers=_H_A, json={})
        assert exec_wf.status_code == 200
        run1 = exec_wf.json()
        assert run1["status"] == "completed"
        assert run1["llm_usage"]["calls_used"] == 0
        assert run1["llm_usage"]["tokens_used"] == 0
        assert run1["plan_json"]["planner_source"] == "compiled_skill_api"
        savings1 = run1["plan_json"]["savings"]
        assert savings1["deterministic"] is True
        assert savings1["tokens_saved"] == 3000
        assert "0 LLM tokens · 100% deterministic · Saved ~$" in savings1["label"]

        # Verify date filter actually kept only the 2-day-old enquiry (1 row, NOT the 20-day-old one!).
        rev1 = client.get(f"/api/v1/tasks/{run1['id']}/review", headers=_H_A).json()
        assert len(rev1["extractions"]) == 1
        assert rev1["extractions"][0]["deduped_row_count"] == 1
        assert rev1["extractions"][0]["metadata_json"]["proof_receipt"]["receipt_id"].startswith("PR-")

        # 2-step Z-Ask flow hits the compiled skill with 0 tokens and syncs assistant bubble.
        conv = client.post("/api/v1/conversations", headers=_H_A, json={"title": "Test"}).json()
        turn = client.post(
            f"/api/v1/conversations/{conv['id']}/messages",
            headers=_H_A,
            json={
                "content": "please open the crm and show all pending enquiries from the last 7 days",
                "execute_immediately": False,
            },
        ).json()
        exec_t = client.post(f"/api/v1/tasks/{turn['task']['id']}/execute", headers=_H_A)
        assert exec_t.status_code == 200
        run2 = exec_t.json()
        assert run2["status"] == "completed"
        assert run2["plan_json"]["planner_source"] == "compiled_skill_api"
        assert run2["plan_json"]["savings"]["skill_id"] == wf["id"]
        assert run2["llm_usage"]["tokens_used"] == 0

    summary = client.get("/api/v1/compiler/summary", headers=_H_A).json()
    assert summary["compiled_skill_count"] == 2
    assert summary["direct_api_skill_count"] == 2
    assert summary["total_zero_llm_runs"] == 2
    assert summary["total_tokens_saved"] == 6000
    assert summary["total_usd_saved"] > 0


def test_upgrade_existing_workflow_and_reject_unsafe_mutations(env):
    client, SessionLocal, _ = env
    with SessionLocal() as db:
        read_task = _seed_task(
            db,
            instruction="Open the CRM and show all accepted quotations.",
            target_url="http://zcrm-ui.test/quotations",
        )
        mut_task = _seed_task(
            db,
            instruction="Open the CRM and create a new lead.",
            target_url="http://zcrm-ui.test/leads",
            steps=[
                {"step_index": 0, "action_type": "navigate", "target": "http://zcrm-ui.test/leads"},
                {"step_index": 1, "action_type": "submit", "target": "button[type=submit]", "requires_approval": True},
            ],
        )
        read_task_id = read_task.id
        mut_task_id = mut_task.id

    # Promote via legacy /workflows/from-task (browser workflow, NOT yet compiled to API).
    w_read = client.post(
        f"/api/v1/workflows/from-task/{read_task_id}?name=Accepted+Quotes",
        headers=_H_A,
    ).json()
    assert w_read["compiler"]["compiled"] is False
    assert w_read["compiler"]["can_upgrade_to_api"] is True

    upgraded = client.post(f"/api/v1/workflows/{w_read['id']}/upgrade-to-api", headers=_H_A)
    assert upgraded.status_code == 200
    u_json = upgraded.json()
    assert u_json["version"] == w_read["version"] + 1
    assert u_json["compiler"]["mode"] == "zcrm_direct_api"
    assert u_json["compiler"]["upgraded_from_browser"] is True

    # Mutating workflow MUST NOT be eligible or upgradeable to read-only Direct API.
    w_mut = client.post(
        f"/api/v1/workflows/from-task/{mut_task_id}?name=Create+Lead",
        headers=_H_A,
    ).json()
    assert w_mut["compiler"]["can_upgrade_to_api"] is False
    bad = client.post(f"/api/v1/workflows/{w_mut['id']}/upgrade-to-api", headers=_H_A)
    assert bad.status_code in (400, 422)


def test_legacy_daily_leads_workflow_repair_and_upgrade_preserves_today_filter(env):
    client, SessionLocal, _ = env
    with SessionLocal() as db:
        src = _seed_task(
            db,
            instruction="today new leads",
            target_url="http://zcrm-ui.test",
            steps=[
                {"step_index": 0, "action_type": "navigate", "target": "http://zcrm-ui.test"},
                {"step_index": 1, "action_type": "select_option", "target": 'button[aria-label="Filter lead status"]', "value": "New"},
                {"step_index": 2, "action_type": "paginate_and_extract"},
            ],
        )
        # Simulate legacy workflow promoted BEFORE date_filter preservation existed.
        wf = WorkflowRecord(
            user_id="zcrm-user-a",
            name="Daily Leads",
            description="Legacy workflow",
            allowed_domains_json=["zcrm-ui.test"],
            parameters_schema_json=[
                {
                    "name": "button_aria_label_filter_lead_status",
                    "description": 'Value for button[aria-label="Filter lead status"]',
                    "required": True,
                    "default": "New",
                    "param_type": "string",
                }
            ],
            actions_json=[
                {"step_index": 0, "action_type": "navigate", "target": "http://zcrm-ui.test", "parameters": {}},
                {"step_index": 1, "action_type": "select_option", "target": 'button[aria-label="Filter lead status"]', "value": "{{button_aria_label_filter_lead_status}}", "parameters": {}},
                {"step_index": 2, "action_type": "paginate_and_extract", "parameters": {}},
            ],
            preconditions_json={},
            postconditions_json={"require_extraction": True},
            source_task_id=src.id,
        )
        db.add(wf)
        db.commit()
        db.refresh(wf)
        wf_id = wf.id

    # Before repair: workflow reports missing_date_filter='today' AND is API-upgradeable,
    # while direct replay STILL fails safely instead of returning unfiltered results!
    listed = next(w for w in client.get("/api/v1/workflows", headers=_H_A).json() if w["id"] == wf_id)
    assert listed["compiler"]["missing_date_filter"] == "today"
    assert listed["compiler"]["can_upgrade_to_api"] is True
    blocked = client.post(f"/api/v1/workflows/{wf_id}/execute", headers=_H_A, json={})
    assert blocked.status_code == 422

    # One-click Repair & Upgrade to Direct API restores 'today' everywhere!
    up = client.post(f"/api/v1/workflows/{wf_id}/upgrade-to-api", headers=_H_A)
    assert up.status_code == 200
    u = up.json()
    assert u["compiler"]["mode"] == "zcrm_direct_api"
    assert u["compiler"]["missing_date_filter"] is None
    assert u["postconditions_json"]["date_filter"]["raw"] == "today"
    ext_step = next(a for a in u["actions_json"] if a["action_type"] == "paginate_and_extract")
    assert ext_step["parameters"]["date_filter"] == "today"

    # Execute upgraded workflow with runtime status parameter override & verify today filter runs!
    class _LeadClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None, params=None):
            assert params.get("status") == "Contacted"
            today_iso = datetime.now(timezone.utc).isoformat()
            old_iso = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
            return _FakeResp(
                {
                    "items": [
                        {"id": "l1", "code": "LD-1", "name": "Today Lead", "email": "t@x.com", "company": "Co", "source": "Web", "status": "Contacted", "priority": "High", "estimated_value": 1000, "created_at": today_iso},
                        {"id": "l2", "code": "LD-2", "name": "Old Lead", "email": "o@x.com", "company": "Co", "source": "Web", "status": "Contacted", "priority": "Low", "estimated_value": 500, "created_at": old_iso},
                    ],
                    "total": 2,
                }
            )

    with patch("app.productivity.zcrm_direct.httpx.Client", _LeadClient):
        run = client.post(
            f"/api/v1/workflows/{wf_id}/execute",
            headers=_H_A,
            json={"params": {"button_aria_label_filter_lead_status": "Contacted"}},
        )
        assert run.status_code == 200
        rj = run.json()
        assert rj["status"] == "completed"
        assert rj["llm_usage"]["tokens_used"] == 0
        rev = client.get(f"/api/v1/tasks/{rj['id']}/review", headers=_H_A).json()
        assert rev["extractions"][0]["deduped_row_count"] == 1
        assert rev["extractions"][0]["rows_json"][0]["CODE"] == "LD-1"

