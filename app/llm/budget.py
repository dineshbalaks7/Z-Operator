"""Per-task LLM request and token budget enforcement."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.exceptions import BudgetExhaustedError


@dataclass
class TaskBudget:
    max_calls: int = 10
    max_total_tokens: int = 12000
    calls_used: int = 0
    tokens_used: int = 0
    cache_hits: int = 0

    def ensure_can_call(self, estimated_tokens: int = 0) -> None:
        if self.calls_used >= self.max_calls:
            raise BudgetExhaustedError(
                f"LLM call budget exhausted ({self.calls_used}/{self.max_calls} calls used). Task suspended.",
                details={
                    "calls_used": self.calls_used,
                    "max_calls": self.max_calls,
                    "tokens_used": self.tokens_used,
                    "max_total_tokens": self.max_total_tokens,
                },
            )
        if self.tokens_used >= self.max_total_tokens:
            raise BudgetExhaustedError(
                f"LLM token budget exhausted ({self.tokens_used}/{self.max_total_tokens} tokens used). Task suspended.",
                details={
                    "calls_used": self.calls_used,
                    "max_calls": self.max_calls,
                    "tokens_used": self.tokens_used,
                    "max_total_tokens": self.max_total_tokens,
                },
            )
        if estimated_tokens > 0 and (self.tokens_used + estimated_tokens) > self.max_total_tokens:
            raise BudgetExhaustedError(
                f"Estimated call ({estimated_tokens} tokens) would exceed remaining LLM token budget "
                f"({self.tokens_used}/{self.max_total_tokens}). Task suspended.",
                details={
                    "calls_used": self.calls_used,
                    "max_calls": self.max_calls,
                    "tokens_used": self.tokens_used,
                    "max_total_tokens": self.max_total_tokens,
                    "estimated_tokens": estimated_tokens,
                },
            )

    def record_attempt(self) -> None:
        """Every outbound LLM attempt (including retries) counts against the call budget."""
        self.calls_used += 1

    def record_tokens(self, total_tokens: int) -> None:
        self.tokens_used += max(0, total_tokens)

    def record_cache_hit(self) -> None:
        self.cache_hits += 1

    def remaining_calls(self) -> int:
        return max(0, self.max_calls - self.calls_used)

    def remaining_tokens(self) -> int:
        return max(0, self.max_total_tokens - self.tokens_used)
