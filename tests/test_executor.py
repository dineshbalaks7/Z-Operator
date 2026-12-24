"""Tests for Module 6: LangGraph Executor (approval pause, cancellation, recovery, verification)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.browser.manager import BrowserSessionManager
from app.core.config import Settings
from app.db.models import TaskRecord
from app.executor.graph import TaskExecutorService
from app.llm.gateway import LLMGateway
from tests.conftest import FakeGroqClient


@pytest.mark.asyncio
async def test_executor_pauses_for_approval_on_delete_action(test_settings: Settings, db_manager):
    delete_plan = {
        "intent": {
            "intent": "delete_action",
            "summary": "Delete enquiry ENQ-1001",
            "target_url": "http://127.0.0.1:8000/demo-crm/enquiries",
            "parameters": {"id": "ENQ-1001"},
            "missing_fields": [],
            "confidence": 0.95,
        },
        "steps": [
            {
                "step_index": 0,
                "action_type": "delete",
                "description": "Delete ENQ-1001",
                "target": "#delete-1001",
                "risk_level": "high",
                "requires_approval": True,
            }
        ],
        "expected_outcome": "ENQ-1001 deleted",
        "verification_rules": {},
        "export_excel": False,
    }
    client = FakeGroqClient(responses=[{"content": delete_plan}])
    gateway = LLMGateway(test_settings, client=client)
    browser_mgr = BrowserSessionManager(test_settings)
    executor = TaskExecutorService(
        settings=test_settings,
        session_factory=db_manager.SessionLocal,
        gateway=gateway,
        browser_manager=browser_mgr,
    )

    with db_manager.SessionLocal() as db:
        task = TaskRecord(user_id="user-a", instruction="Delete enquiry ENQ-1001", status="pending")
        db.add(task)
        db.commit()
        db.refresh(task)
        task_id = task.id

    with patch.object(browser_mgr, "create_or_get_session", new=AsyncMock()) as mock_sess:
        mock_sess.return_value = type("S", (), {"page": type("P", (), {"url": ""})()})()
        await executor.run_task(task_id)

    with db_manager.SessionLocal() as db:
        updated = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
        assert updated.status == "awaiting_approval"
        assert len(updated.approvals) == 1
        assert updated.approvals[0].action_type == "delete"
        assert updated.llm_calls_used == 1


@pytest.mark.asyncio
async def test_executor_respects_cancellation(test_settings: Settings, db_manager):
    client = FakeGroqClient(responses=[])
    gateway = LLMGateway(test_settings, client=client)
    browser_mgr = BrowserSessionManager(test_settings)
    executor = TaskExecutorService(
        settings=test_settings,
        session_factory=db_manager.SessionLocal,
        gateway=gateway,
        browser_manager=browser_mgr,
    )

    with db_manager.SessionLocal() as db:
        task = TaskRecord(
            user_id="user-a",
            instruction="Open the demo CRM, retrieve all pending enquiries and generate an Excel report.",
            status="pending",
            cancel_requested=True,
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        task_id = task.id

    await executor.run_task(task_id)
    with db_manager.SessionLocal() as db:
        updated = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
        assert updated.status == "cancelled"


@pytest.mark.asyncio
async def test_executor_never_marks_unverified_goal_completed(test_settings: Settings, db_manager):
    client = FakeGroqClient(responses=[])
    gateway = LLMGateway(test_settings, client=client)
    browser_mgr = BrowserSessionManager(test_settings)
    executor = TaskExecutorService(
        settings=test_settings,
        session_factory=db_manager.SessionLocal,
        gateway=gateway,
        browser_manager=browser_mgr,
    )

    with db_manager.SessionLocal() as db:
        task = TaskRecord(
            user_id="user-a",
            instruction="Verify extraction",
            status="running",
            plan_json={
                "intent": {"intent": "extract_data", "summary": "Extract"},
                "steps": [],
                "verification_rules": {"require_extraction": True, "require_excel": True},
            },
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        task_id = task.id

    await executor.run_task(task_id, resume_from_step=0)
    with db_manager.SessionLocal() as db:
        updated = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
        assert updated.status == "failed"
        assert updated.verification_json["verified"] is False
