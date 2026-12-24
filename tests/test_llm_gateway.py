"""Tests for Module 2: Centralised LLM Gateway."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import BudgetExhaustedError, RateLimitError
from app.llm.budget import TaskBudget
from app.llm.gateway import LLMGateway
from app.schemas.llm import LLMTaskRequest
from app.schemas.plan import IntentUnderstanding
from tests.conftest import FakeGroqClient


class FakeRateLimitError(Exception):
    def __init__(self, message: str = "429 Rate limit exceeded", retry_after: str | None = None):
        super().__init__(message)
        self.status_code = 429
        self.response = type("Resp", (), {"headers": {"Retry-After": retry_after} if retry_after else {}})()


def test_settings_enforces_groq_and_locked_model():
    with pytest.raises(ValidationError):
        Settings(llm_provider="openai")
    with pytest.raises(ValidationError):
        Settings(llm_model="llama3-70b-8192")


@pytest.mark.asyncio
async def test_gateway_caching_and_user_isolation(test_settings: Settings, db_session):
    payload = {
        "intent": "navigate",
        "summary": "Open home page",
        "target_url": "http://127.0.0.1:8000/demo-crm",
        "parameters": {},
        "missing_fields": [],
        "confidence": 0.9,
    }
    client = FakeGroqClient(
        responses=[
            {"content": payload, "prompt_tokens": 100, "completion_tokens": 50},
            {"content": payload, "prompt_tokens": 100, "completion_tokens": 50},
        ]
    )
    gateway = LLMGateway(test_settings, client=client)
    req = LLMTaskRequest(
        operation="intent_check",
        system_prompt="Return JSON.",
        user_prompt="Open home",
        response_schema=IntentUnderstanding,
        reasoning_effort="low",
    )

    r1 = await gateway.complete_json(db_session, user_id="user-a", request=req)
    assert r1.cache_hit is False
    assert r1.model == "openai/gpt-oss-20b"
    assert r1.total_tokens == 150
    assert client.calls[0]["reasoning_effort"] == "low"

    # Same user gets cache hit (0 extra outbound calls)
    r2 = await gateway.complete_json(db_session, user_id="user-a", request=req)
    assert r2.cache_hit is True
    assert len(client.calls) == 1

    # Different user MUST NOT read user-a's cache entry
    r3 = await gateway.complete_json(db_session, user_id="user-b", request=req)
    assert r3.cache_hit is False
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_gateway_enforces_call_and_token_budgets(test_settings: Settings, db_session):
    client = FakeGroqClient(
        responses=[
            {"content": {"ok": True}, "prompt_tokens": 500, "completion_tokens": 500},
        ]
    )
    gateway = LLMGateway(test_settings, client=client)
    budget = TaskBudget(max_calls=1, max_total_tokens=600)
    req = LLMTaskRequest(operation="op", system_prompt="sys", user_prompt="usr", use_cache=False)

    await gateway.complete_json(db_session, user_id="user-a", request=req, budget=budget)
    assert budget.calls_used == 1
    assert budget.tokens_used == 1000

    with pytest.raises(BudgetExhaustedError):
        await gateway.complete_json(db_session, user_id="user-a", request=req, budget=budget)


@pytest.mark.asyncio
async def test_gateway_retries_count_against_budget(test_settings: Settings, db_session):
    client = FakeGroqClient(
        responses=[
            RuntimeError("temporary error"),
            {"content": {"recovered": True}, "prompt_tokens": 40, "completion_tokens": 20},
        ]
    )
    gateway = LLMGateway(test_settings, client=client)
    budget = TaskBudget(max_calls=2, max_total_tokens=1000)
    req = LLMTaskRequest(operation="op", system_prompt="sys", user_prompt="usr", use_cache=False)

    res = await gateway.complete_json(db_session, user_id="user-a", request=req, budget=budget)
    assert res.data == {"recovered": True}
    assert res.attempts == 2
    assert budget.calls_used == 2  # Retry counted!


@pytest.mark.asyncio
async def test_gateway_handles_rate_limit_without_infinite_retry(test_settings: Settings, db_session):
    client = FakeGroqClient(
        responses=[
            FakeRateLimitError("Too many requests", retry_after="0.01"),
            FakeRateLimitError("Still limited", retry_after="60"),
        ]
    )
    gateway = LLMGateway(test_settings, client=client)
    req = LLMTaskRequest(operation="op", system_prompt="sys", user_prompt="usr", use_cache=False)

    with pytest.raises(RateLimitError):
        await gateway.complete_json(db_session, user_id="user-a", request=req)
    # Stops immediately when Retry-After exceeds max wait — never loops continuously.
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_gateway_concurrency_limit_serializes_calls(test_settings: Settings, db_session):
    active = 0
    max_seen = 0

    class TrackingClient(FakeGroqClient):
        async def _create(self, **kwargs):
            nonlocal active, max_seen
            active += 1
            max_seen = max(max_seen, active)
            await asyncio.sleep(0.03)
            active -= 1
            return await super()._create(**kwargs)

    client = TrackingClient(
        responses=[
            {"content": {"n": 1}},
            {"content": {"n": 2}},
        ]
    )
    gateway = LLMGateway(test_settings, client=client)
    req1 = LLMTaskRequest(operation="op", system_prompt="s", user_prompt="u1", use_cache=False)
    req2 = LLMTaskRequest(operation="op", system_prompt="s", user_prompt="u2", use_cache=False)

    await asyncio.gather(
        gateway.complete_json(db_session, user_id="user-a", request=req1),
        gateway.complete_json(db_session, user_id="user-a", request=req2),
    )
    assert max_seen == 1
