"""Structured domain error hierarchy mapped 1:1 to HTTP API error contracts."""

from __future__ import annotations

from typing import Any


class FinOpsError(Exception):
    """Base error for all Aegis FinOps domain and control-plane failures."""

    status_code: int = 500
    code: str = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = details if details is not None else {}


class InvalidRequestError(FinOpsError):
    status_code = 400
    code = "INVALID_REQUEST"


class UnauthorizedError(FinOpsError):
    status_code = 401
    code = "UNAUTHORIZED"


class BudgetExceededError(FinOpsError):
    status_code = 402
    code = "BUDGET_EXCEEDED"


class SqlPolicyBlockedError(FinOpsError):
    status_code = 403
    code = "SQL_POLICY_BLOCKED"


class ForbiddenError(FinOpsError):
    status_code = 403
    code = "FORBIDDEN"


class NotFoundError(FinOpsError):
    status_code = 404
    code = "NOT_FOUND"


class IdempotencyInFlightError(FinOpsError):
    status_code = 409
    code = "IDEMPOTENCY_IN_FLIGHT"


class IdempotencyKeyReusedError(FinOpsError):
    status_code = 422
    code = "IDEMPOTENCY_KEY_REUSED"


class RateLimitExceededError(FinOpsError):
    status_code = 429
    code = "RATE_LIMIT_EXCEEDED"

    def __init__(
        self,
        message: str,
        *,
        retry_after_s: int = 1,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.retry_after_s = max(1, retry_after_s)


class UpstreamProviderError(FinOpsError):
    status_code = 502
    code = "UPSTREAM_PROVIDER_ERROR"


class ControlPlaneUnavailableError(FinOpsError):
    status_code = 503
    code = "CONTROL_PLANE_UNAVAILABLE"


class UpstreamTimeoutError(FinOpsError):
    status_code = 504
    code = "UPSTREAM_TIMEOUT"
