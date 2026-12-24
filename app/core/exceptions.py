"""Domain exception hierarchy and FastAPI exception handlers."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class ZOperatorError(Exception):
    status_code: int = 500
    error_code: str = "internal_error"

    def __init__(self, message: str, *, details: dict | None = None, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}
        if status_code is not None:
            self.status_code = status_code


class AuthenticationError(ZOperatorError):
    status_code = 401
    error_code = "authentication_failed"


class AuthorizationError(ZOperatorError):
    status_code = 403
    error_code = "forbidden"


class NotFoundError(ZOperatorError):
    status_code = 404
    error_code = "not_found"


class ValidationFailedError(ZOperatorError):
    status_code = 422
    error_code = "validation_failed"


class PolicyViolationError(ZOperatorError):
    status_code = 403
    error_code = "policy_violation"


class BudgetExhaustedError(ZOperatorError):
    status_code = 429
    error_code = "llm_budget_exhausted"


class RateLimitError(ZOperatorError):
    status_code = 429
    error_code = "llm_rate_limited"


class LLMGatewayError(ZOperatorError):
    status_code = 502
    error_code = "llm_gateway_error"


class ModelPolicyError(ZOperatorError):
    status_code = 400
    error_code = "model_policy_violation"


class ApprovalRequiredError(ZOperatorError):
    status_code = 409
    error_code = "approval_required"


class BrowserError(ZOperatorError):
    status_code = 500
    error_code = "browser_error"


class BrowserStartupError(BrowserError):
    status_code = 503
    error_code = 'browser_startup_error'


class TaskCancelledError(ZOperatorError):
    status_code = 409
    error_code = "task_cancelled"


class TaskTimeoutError(ZOperatorError):
    status_code = 504
    error_code = "task_timeout"


class ManualInterventionRequiredError(ZOperatorError):
    status_code = 409
    error_code = "manual_intervention_required"


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ZOperatorError)
    async def handle_domain_error(request: Request, exc: ZOperatorError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": exc.error_code,
                "message": exc.message,
                "details": exc.details,
                "path": str(request.url.path),
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        from app.core.logging import get_logger

        logger = get_logger("app.exceptions")
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": "internal_server_error",
                "message": "An unexpected internal error occurred.",
                "path": str(request.url.path),
            },
        )
