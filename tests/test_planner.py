"""Tests for Module 5: Intent Engine & Deterministic Task Planner."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.llm.gateway import LLMGateway
from app.planner.engine import IntentPlannerEngine
from app.planner.router import route_deterministically
from app.schemas.plan import ActionType
from tests.conftest import FakeGroqClient


def test_deterministic_router_handles_acceptance_prompt_with_zero_llm(test_settings: Settings):
    plan = route_deterministically(
        "Open the demo CRM, retrieve all pending enquiries and generate an Excel report.",
        target_url=test_settings.base_demo_url + "/enquiries",
        settings=test_settings,
    )
    assert plan is not None
    assert plan.planner_source == "deterministic"
    assert plan.export_excel is True
    assert plan.intent.intent == "filter_and_extract"
    assert plan.intent.parameters["status_filter"] == "Pending"
    action_types = [s.action_type for s in plan.steps]
    assert ActionType.NAVIGATE in action_types
    assert ActionType.SELECT_OPTION in action_types
    assert ActionType.PAGINATE_AND_EXTRACT in action_types
    assert ActionType.EXPORT_EXCEL in action_types


@pytest.mark.asyncio
async def test_planner_requests_clarification_instead_of_inventing_values(
    test_settings: Settings, db_session
):
    clarification_plan = {
        "intent": {
            "intent": "clarification_needed",
            "summary": "Create enquiry missing customer email and subject",
            "target_url": None,
            "parameters": {},
            "missing_fields": ["email", "subject"],
            "clarification_question": "Please provide the customer's email address and enquiry subject.",
            "confidence": 0.9,
        },
        "steps": [],
        "expected_outcome": "Clarification received",
        "verification_rules": {},
        "export_excel": False,
    }
    client = FakeGroqClient(responses=[{"content": clarification_plan}])
    gateway = LLMGateway(test_settings, client=client)
    engine = IntentPlannerEngine(test_settings, gateway)

    plan = await engine.build_initial_plan(
        db_session,
        user_id="user-a",
        task_id=None,
        instruction="Create a new enquiry for Priya",
        target_url="http://localhost:5174",
    )
    assert plan.planner_source == "llm"
    assert plan.intent.intent == "clarification_needed"
    assert "email" in plan.intent.missing_fields
    assert plan.intent.clarification_question
    assert len(client.calls) == 1
