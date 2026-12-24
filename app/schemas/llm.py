"""LLM Gateway schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class LLMUsageSummary(BaseModel):
    calls_used: int = 0
    max_calls: int = 10
    tokens_used: int = 0
    max_tokens: int = 12000
    cache_hits: int = 0
    provider: str = "groq"
    model: str = "openai/gpt-oss-20b"


class LLMUsageLogResponse(BaseModel):
    id: str
    task_id: str | None = None
    operation: str
    provider: str
    model: str
    reasoning_effort: str | None = None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: float
    cache_hit: bool
    attempt_number: int
    status: str
    error_message: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class LLMStatsResponse(BaseModel):
    total_calls: int
    successful_calls: int
    failed_calls: int
    rate_limited_calls: int
    cache_hits: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    tokens_saved_by_cache: int
    provider: str = "groq"
    model: str = "openai/gpt-oss-20b"


class LLMTaskRequest(BaseModel):
    operation: str
    system_prompt: str
    user_prompt: str
    response_schema: type[BaseModel] | None = None
    reasoning_effort: Literal["low", "medium", "high"] = "low"
    max_output_tokens: int = Field(default=800, ge=64, le=4096)
    temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    use_cache: bool = True
    cache_namespace: str = ""

    model_config = {"arbitrary_types_allowed": True}


class LLMTaskResult(BaseModel):
    data: dict[str, Any]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    cache_hit: bool = False
    model: str = "openai/gpt-oss-20b"
    provider: str = "groq"
    attempts: int = 1
