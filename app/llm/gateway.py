"""Centralised LLM Gateway enforcing Groq + openai/gpt-oss-20b, caching, budgets, and retries."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.core.config import ALLOWED_LLM_MODEL, ALLOWED_LLM_PROVIDER, Settings
from app.core.exceptions import (
    BudgetExhaustedError,
    LLMGatewayError,
    ModelPolicyError,
    RateLimitError,
)
from app.core.logging import get_logger
from app.db.models import LLMUsageLogRecord, TaskRecord
from app.llm.budget import TaskBudget
from app.llm.cache import LLMCache, build_cache_key
from app.llm.rate_limiter import LLMRateLimiter
from app.schemas.llm import LLMTaskRequest, LLMTaskResult

logger = get_logger("app.llm.gateway")


def build_schema_prompt(system_prompt: str, schema: type[BaseModel] | None) -> str:
    if schema is None:
        return system_prompt
    return system_prompt + '\nRequired output JSON Schema (follow required fields and enums exactly):\n' + json.dumps(
        schema.model_json_schema(), separators=(',', ':'))


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract and parse a JSON object from LLM text, stripping optional markdown fences."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            raise LLMGatewayError("LLM response did not contain valid JSON.")
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise LLMGatewayError(f"Failed to parse JSON from LLM response: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMGatewayError("LLM JSON response must be a top-level object.")
    return parsed


def _is_rate_limit_exception(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    if "ratelimit" in name:
        return True
    status_code = getattr(exc, "status_code", None)
    if status_code == 429:
        return True
    return "429" in str(exc) or "rate limit" in str(exc).lower()


class LLMGateway:
    """Single mandatory entrypoint for all LLM calls in Z-Operator."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: Any | None = None,
        cache: LLMCache | None = None,
        rate_limiter: LLMRateLimiter | None = None,
    ) -> None:
        self.settings = settings
        self.provider = settings.llm_provider
        self.model = settings.llm_model
        if self.provider != ALLOWED_LLM_PROVIDER:
            raise ModelPolicyError(f"Provider '{self.provider}' is forbidden; only '{ALLOWED_LLM_PROVIDER}' is allowed.")
        if self.model != ALLOWED_LLM_MODEL:
            raise ModelPolicyError(f"Model '{self.model}' is forbidden; only '{ALLOWED_LLM_MODEL}' is allowed.")

        self._client = client
        self.cache = cache or LLMCache(
            ttl_seconds=settings.llm_cache_ttl_seconds,
            enabled=settings.llm_cache_enabled,
        )
        self.rate_limiter = rate_limiter or LLMRateLimiter(
            max_concurrent=settings.max_concurrent_llm_requests,
            max_wait_seconds=settings.llm_rate_limit_max_wait_seconds,
        )
        self._model_verified: bool = client is not None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.settings.groq_api_key:
            raise LLMGatewayError(
                "GROQ_API_KEY is not configured. Set GROQ_API_KEY in .env to enable live LLM calls."
            )
        from groq import AsyncGroq

        self._client = AsyncGroq(
            api_key=self.settings.groq_api_key,
            timeout=self.settings.llm_timeout_seconds,
            max_retries=0,  # Retries are strictly managed here and counted against budgets.
        )
        return self._client

    async def verify_model_availability(self) -> bool:
        """Verify that the locked Groq model is available."""
        if self._model_verified:
            return True
        client = self._get_client()
        try:
            models_resp = await client.models.list()
            ids = {m.id for m in getattr(models_resp, "data", [])}
            if ids and self.model not in ids:
                raise ModelPolicyError(
                    f"Required model '{self.model}' is not available from Groq.",
                    details={"available_count": len(ids)},
                )
            self._model_verified = True
            return True
        except ModelPolicyError:
            raise
        except Exception as exc:
            logger.warning("Could not verify Groq model list: %s", exc)
            return False

    def _log_usage(
        self,
        db: Session,
        *,
        task_id: str | None,
        user_id: str,
        operation: str,
        reasoning_effort: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        latency_ms: float,
        cache_hit: bool,
        attempt_number: int,
        status: str,
        error_message: str | None = None,
    ) -> None:
        db.add(
            LLMUsageLogRecord(
                task_id=task_id,
                user_id=user_id,
                operation=operation,
                provider=self.provider,
                model=self.model,
                reasoning_effort=reasoning_effort,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                latency_ms=latency_ms,
                cache_hit=cache_hit,
                attempt_number=attempt_number,
                status=status,
                error_message=error_message,
            )
        )
        if task_id:
            task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
            if task:
                if cache_hit:
                    task.cache_hits = (task.cache_hits or 0) + 1
                else:
                    task.llm_calls_used = (task.llm_calls_used or 0) + 1
                    task.llm_tokens_used = (task.llm_tokens_used or 0) + total_tokens
        db.commit()

    def _validate_response(
        self, payload: dict[str, Any], schema: type[BaseModel] | None
    ) -> dict[str, Any]:
        if schema is None:
            return payload
        try:
            validated = schema.model_validate(payload)
            return validated.model_dump(mode="json")
        except ValidationError as exc:
            errors = exc.errors(include_input=False, include_url=False)
            raise LLMGatewayError(
                'LLM response did not match the required schema.',
                details={"validation_errors": errors},
            ) from exc

    async def complete_json(
        self,
        db: Session,
        *,
        user_id: str,
        request: LLMTaskRequest,
        task_id: str | None = None,
        budget: TaskBudget | None = None,
    ) -> LLMTaskResult:
        """Execute a budgeted, cached, rate-limited, Pydantic-validated JSON LLM call."""
        active_budget = budget or TaskBudget(
            max_calls=self.settings.max_llm_calls_per_task,
            max_total_tokens=self.settings.max_total_tokens_per_task,
        )

        system_prompt = build_schema_prompt(request.system_prompt, request.response_schema)
        cache_key = build_cache_key(
            user_id=user_id,
            operation=request.operation,
            model=self.model,
            system_prompt=system_prompt,
            user_prompt=request.user_prompt,
            namespace=request.cache_namespace,
        )

        if request.use_cache:
            cached = self.cache.get(db, user_id=user_id, cache_key=cache_key)
            if cached is not None:
                validated = self._validate_response(cached, request.response_schema)
                active_budget.record_cache_hit()
                self._log_usage(
                    db,
                    task_id=task_id,
                    user_id=user_id,
                    operation=request.operation,
                    reasoning_effort=request.reasoning_effort,
                    prompt_tokens=0,
                    completion_tokens=0,
                    total_tokens=0,
                    latency_ms=0.0,
                    cache_hit=True,
                    attempt_number=0,
                    status="cache_hit",
                )
                return LLMTaskResult(
                    data=validated,
                    cache_hit=True,
                    model=self.model,
                    provider=self.provider,
                    attempts=0,
                )

        max_attempts = 1 + self.settings.max_llm_retries
        last_error: Exception | None = None
        repair_feedback = ''

        for attempt in range(1, max_attempts + 1):
            # Enforce budget BEFORE every attempt (including retries).
            active_budget.ensure_can_call()
            active_budget.record_attempt()

            await self.rate_limiter.acquire()
            start = time.perf_counter()
            prompt_tokens = completion_tokens = total_tokens = 0
            try:
                client = self._get_client()
                await self.verify_model_availability()

                kwargs: dict[str, Any] = {
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": system_prompt + repair_feedback},
                        {"role": "user", "content": request.user_prompt},
                    ],
                    "temperature": request.temperature,
                    "max_tokens": request.max_output_tokens,
                    "response_format": {"type": "json_object"},
                }
                # Groq openai/gpt-oss-20b supports reasoning_effort for low-cost simple calls.
                if request.reasoning_effort:
                    kwargs["reasoning_effort"] = request.reasoning_effort

                response = await client.chat.completions.create(**kwargs)
                latency_ms = (time.perf_counter() - start) * 1000.0

                usage = getattr(response, "usage", None)
                prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
                total_tokens = int(
                    getattr(usage, "total_tokens", 0) or (prompt_tokens + completion_tokens)
                )
                active_budget.record_tokens(total_tokens)

                raw_content = response.choices[0].message.content or "{}"
                parsed = _extract_json_object(raw_content)
                validated = self._validate_response(parsed, request.response_schema)

                self._log_usage(
                    db,
                    task_id=task_id,
                    user_id=user_id,
                    operation=request.operation,
                    reasoning_effort=request.reasoning_effort,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    latency_ms=latency_ms,
                    cache_hit=False,
                    attempt_number=attempt,
                    status="success",
                )

                if request.use_cache:
                    self.cache.set(
                        db,
                        user_id=user_id,
                        cache_key=cache_key,
                        operation=request.operation,
                        model=self.model,
                        response_json=validated,
                        tokens_saved=total_tokens,
                    )

                return LLMTaskResult(
                    data=validated,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    latency_ms=latency_ms,
                    cache_hit=False,
                    model=self.model,
                    provider=self.provider,
                    attempts=attempt,
                )

            except BudgetExhaustedError:
                raise

            except Exception as exc:
                latency_ms = (time.perf_counter() - start) * 1000.0
                last_error = exc
                if isinstance(exc, LLMGatewayError) and exc.details.get('validation_errors'):
                    repair_feedback = ('\nYour previous JSON failed validation. Return a complete corrected object; '
                        'do not invent selectors or user values. Validation issues: ' + json.dumps([
                            {'path': list(e['loc']), 'type': e['type'], 'message': e['msg']}
                            for e in exc.details['validation_errors'][:20]
                        ]))
                if _is_rate_limit_exception(exc):
                    retry_after = self.rate_limiter.extract_retry_after(exc)
                    self._log_usage(
                        db,
                        task_id=task_id,
                        user_id=user_id,
                        operation=request.operation,
                        reasoning_effort=request.reasoning_effort,
                        prompt_tokens=0,
                        completion_tokens=0,
                        total_tokens=0,
                        latency_ms=latency_ms,
                        cache_hit=False,
                        attempt_number=attempt,
                        status="rate_limited",
                        error_message=str(exc),
                    )
                    # Honor Retry-After if bounded, but never continuously retry.
                    if attempt < max_attempts and retry_after is not None and retry_after <= self.settings.llm_rate_limit_max_wait_seconds:
                        await self.rate_limiter.set_cooldown(retry_after)
                        continue
                    raise RateLimitError(
                        "Groq LLM rate limit reached. Request was not continuously retried.",
                        details={
                            "attempts": attempt,
                            "retry_after_seconds": retry_after,
                        },
                    ) from exc

                self._log_usage(
                    db,
                    task_id=task_id,
                    user_id=user_id,
                    operation=request.operation,
                    reasoning_effort=request.reasoning_effort,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    latency_ms=latency_ms,
                    cache_hit=False,
                    attempt_number=attempt,
                    status="error",
                    error_message=str(exc),
                )
                if attempt < max_attempts:
                    await asyncio.sleep(min(0.5 * (2 ** (attempt - 1)), 2.0))
                    continue
                raise LLMGatewayError(
                    f"LLM request failed after {attempt} attempt(s): {exc}",
                    details={"attempts": attempt},
                ) from exc
            finally:
                self.rate_limiter.release()

        raise LLMGatewayError(f"LLM request exhausted retries: {last_error}")
