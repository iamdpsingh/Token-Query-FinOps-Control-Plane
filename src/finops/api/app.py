"""FastAPI application factory with middleware, lifespan ledger worker, and error handling."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import FastAPI, Request, Response

from finops.api.container import AppContainer, build_container
from finops.api.errors import register_exception_handlers
from finops.api.routes import build_router
from finops.api.settings import Settings


def create_app(
    *,
    settings: Settings | None = None,
    container: AppContainer | None = None,
) -> FastAPI:
    """Create and wire the Aegis Token & Query FinOps Control Plane ASGI application."""
    resolved_container = container if container is not None else build_container(settings)

    @contextlib.asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        worker_task = asyncio.create_task(resolved_container.ledger_worker.run_forever())
        try:
            yield
        finally:
            resolved_container.ledger_worker.stop()
            with contextlib.suppress(asyncio.CancelledError):
                await worker_task
            await resolved_container.ledger_worker.drain_all()
            if resolved_container.duckdb_warehouse is not None:
                resolved_container.duckdb_warehouse.close()

    app = FastAPI(
        title="Aegis — Token & Query FinOps Control Plane",
        version="1.0.0",
        lifespan=_lifespan,
    )
    app.state.container = resolved_container
    register_exception_handlers(app)
    app.include_router(build_router())

    @app.middleware("http")
    async def _request_context_and_metrics(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:16]}"
        request.state.request_id = req_id
        start = time.perf_counter()
        response = await call_next(request)
        duration_s = time.perf_counter() - start

        route = request.scope.get("route")
        route_template = getattr(route, "path", request.url.path)
        resolved_container.metrics.record_http_request(
            method=request.method,
            route=str(route_template),
            status_code=response.status_code,
            duration_s=duration_s,
        )
        response.headers.setdefault("X-Request-Id", req_id)
        response.headers.setdefault("X-FinOps-Request-Id", req_id)
        return response

    return app
