"""FastAPI exception handlers mapping FinOpsError hierarchy to structured JSON errors."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from finops.domain.errors import FinOpsError, RateLimitExceededError


def register_exception_handlers(app: FastAPI) -> None:
    """Attach structured JSON error handlers for all FinOpsError subclasses."""

    @app.exception_handler(FinOpsError)
    async def _handle_finops_error(request: Request, exc: FinOpsError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "unknown")
        headers: dict[str, str] = {"X-FinOps-Request-Id": str(request_id)}
        if isinstance(exc, RateLimitExceededError):
            headers["Retry-After"] = str(exc.retry_after_s)
        return JSONResponse(
            status_code=exc.status_code,
            headers=headers,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": str(request_id),
                    "details": exc.details,
                }
            },
        )
