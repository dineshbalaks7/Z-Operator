"""Shared pytest fixtures with isolated temp SQLite DB and mocked Groq client."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import Settings
from app.db.migrations import run_migrations
from app.db.session import DatabaseManager


class FakeGroqClient:
    """Mock AsyncGroq client returning queued JSON payloads or raising queued errors."""

    def __init__(self, responses: list[Any] | None = None, models: list[str] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []
        self._models = models if models is not None else ["openai/gpt-oss-20b"]
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.models = SimpleNamespace(list=self._list_models)

    async def _list_models(self):
        return SimpleNamespace(data=[SimpleNamespace(id=m) for m in self._models])

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            raise RuntimeError("FakeGroqClient has no queued responses.")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        content = item["content"]
        if not isinstance(content, str):
            content = json.dumps(content)
        prompt_tokens = item.get("prompt_tokens", 120)
        completion_tokens = item.get("completion_tokens", 80)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
        )


@pytest.fixture
def test_settings(tmp_path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test_zop.db'}",
        storage_dir=str(tmp_path / "artifacts"),
        browser_profiles_dir=str(tmp_path / "profiles"),
        api_keys="user-a:key-a,user-b:key-b",
        require_auth=True,
        groq_api_key="gsk_mocked_for_tests",
        llm_provider="groq",
        llm_model="openai/gpt-oss-20b",
        llm_reasoning_effort="low",
        # Known workflow fixtures exercise zero-call routing.
        # LLM query tests enable forced mode separately when needed.
        use_llm_for_chat=False,
        max_llm_calls_per_task=10,
        max_total_tokens_per_task=12000,
        max_concurrent_llm_requests=1,
        max_llm_retries=2,
        llm_cache_enabled=True,
        llm_rate_limit_max_wait_seconds=1.0,
        allowed_hosts="127.0.0.1,localhost,testserver",
        browser_headless=True,
    )


@pytest.fixture
def db_manager(test_settings: Settings) -> DatabaseManager:
    mgr = DatabaseManager(test_settings.database_url)
    run_migrations(mgr.engine)
    yield mgr
    mgr.dispose()


@pytest.fixture
def db_session(db_manager: DatabaseManager):
    session = db_manager.SessionLocal()
    try:
        yield session
    finally:
        session.close()
