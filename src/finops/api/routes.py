"""FastAPI route definitions for LLM gateway, SQL cost guard, admin, analytics, and UI."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from finops.api.container import AppContainer
from finops.api.schemas import (
    CachePurgeRequestSchema,
    ChatCompletionRequestSchema,
    SqlAnalyzeRequestSchema,
    SqlExecuteRequestSchema,
    TenantUpsertRequestSchema,
)
from finops.api.ui import PLAYGROUND_HTML
from finops.domain.errors import ForbiddenError, NotFoundError, UnauthorizedError
from finops.domain.models import (
    CacheControlMode,
    ChatMessage,
    ChatRequest,
    RoutingMode,
    TenantPolicy,
    micro_usd_to_usd_str,
    usd_to_micro_usd,
)


def _container(request: Request) -> AppContainer:
    container: AppContainer = request.app.state.container
    return container


def _require_admin(request: Request, x_admin_api_key: str | None) -> None:
    expected = _container(request).settings.admin_api_key.get_secret_value()
    if not x_admin_api_key or not hmac.compare_digest(x_admin_api_key, expected):
        raise UnauthorizedError("Invalid or missing X-Admin-API-Key header")


def _parse_cache_control(raw: str | None) -> CacheControlMode:
    if not raw:
        return CacheControlMode.DEFAULT
    normalized = raw.strip().lower()
    if normalized == "no-cache":
        return CacheControlMode.NO_CACHE
    if normalized == "no-store":
        return CacheControlMode.NO_STORE
    return CacheControlMode.DEFAULT


def _parse_routing_mode(raw: str | None) -> RoutingMode:
    if not raw:
        return RoutingMode.AUTO
    normalized = raw.strip().lower()
    if normalized == "fast":
        return RoutingMode.FAST
    if normalized == "frontier":
        return RoutingMode.FRONTIER
    return RoutingMode.AUTO


def _hash_optional_json(obj: Any) -> str:
    if not obj:
        return "none"
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def playground_ui() -> HTMLResponse:
        return HTMLResponse(content=PLAYGROUND_HTML)

    @router.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/readyz")
    async def readyz(request: Request) -> dict[str, Any]:
        c = _container(request)
        return {
            "status": "ready",
            "cloud_provider": c.settings.cloud_provider,
            "llm_provider": c.llm_provider.provider_name,
            "warehouse_dialect": c.warehouse.dialect,
            "cache_circuit_breaker_open": c.cache_service.circuit_breaker_open,
        }

    @router.get("/metrics")
    async def metrics(request: Request) -> Response:
        c = _container(request)
        payload = generate_latest(c.metrics.registry)
        return Response(content=payload, media_type=CONTENT_TYPE_LATEST)

    @router.post("/v1/chat/completions")
    async def chat_completions(
        request: Request,
        body: ChatCompletionRequestSchema,
        authorization: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        x_finops_feature_tag: str = Header(default="default", alias="X-FinOps-Feature-Tag"),
        x_finops_cache_control: str | None = Header(default=None, alias="X-FinOps-Cache-Control"),
        x_finops_routing_mode: str | None = Header(default=None, alias="X-FinOps-Routing-Mode"),
    ) -> Response:
        c = _container(request)
        if not authorization:
            raise UnauthorizedError("Missing Authorization Bearer header")
        policy = await c.auth_service.authenticate(authorization)
        request_id = str(getattr(request.state, "request_id", "req_unknown"))

        domain_req = ChatRequest(
            tenant_id=policy.tenant_id,
            model=body.model,
            messages=tuple(ChatMessage(role=m.role, content=m.content) for m in body.messages),
            temperature=body.temperature,
            max_tokens=body.max_tokens,
            stream=body.stream,
            has_tools=bool(body.tools),
            tools_hash=_hash_optional_json(body.tools),
            response_format_hash=_hash_optional_json(body.response_format),
            feature_tag=x_finops_feature_tag or "default",
            cache_control=_parse_cache_control(x_finops_cache_control),
            routing_mode=_parse_routing_mode(x_finops_routing_mode),
        )

        # Streaming SSE path
        if body.stream:
            stream_result = await c.gateway_service.stream(
                policy=policy,
                request=domain_req,
                request_id=request_id,
            )

            async def _sse_generator() -> AsyncIterator[str]:
                async for chunk in stream_result.chunks:
                    frame: dict[str, Any] = {
                        "id": chunk.response_id,
                        "object": "chat.completion.chunk",
                        "created": int(time.time()),
                        "model": chunk.model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": chunk.delta_content}
                                if chunk.delta_content
                                else {},
                                "finish_reason": chunk.finish_reason,
                            }
                        ],
                    }
                    if chunk.usage is not None:
                        frame["usage"] = {
                            "prompt_tokens": chunk.usage.input_tokens,
                            "completion_tokens": chunk.usage.output_tokens,
                            "cached_input_tokens": chunk.usage.cached_input_tokens,
                            "reasoning_tokens": chunk.usage.reasoning_tokens,
                            "total_tokens": chunk.usage.total_tokens,
                        }
                    yield f"data: {json.dumps(frame)}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(
                _sse_generator(),
                media_type="text/event-stream",
                headers=stream_result.headers,
            )

        # Idempotency check for non-streaming completions
        if idempotency_key:
            outcome = await c.idempotency_service.claim_or_replay(
                tenant_id=policy.tenant_id,
                idempotency_key=idempotency_key,
                payload=body.model_dump(mode="json"),
            )
            if outcome.replayed and outcome.response_body is not None:
                replay_headers = dict(outcome.response_headers or {})
                replay_headers["X-FinOps-Idempotency-Replayed"] = "true"
                return JSONResponse(
                    status_code=outcome.response_status or 200,
                    content=outcome.response_body,
                    headers=replay_headers,
                )

        result = await c.gateway_service.complete(
            policy=policy,
            request=domain_req,
            request_id=request_id,
        )
        response_payload: dict[str, Any] = {
            "id": result.response.response_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": result.response.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": result.response.content},
                    "finish_reason": result.response.finish_reason,
                }
            ],
            "usage": {
                "prompt_tokens": result.response.usage.input_tokens,
                "completion_tokens": result.response.usage.output_tokens,
                "cached_input_tokens": result.response.usage.cached_input_tokens,
                "reasoning_tokens": result.response.usage.reasoning_tokens,
                "total_tokens": result.response.usage.total_tokens,
            },
            "finops": {
                "request_id": result.request_id,
                "provider": result.response.provider,
                "route_tier": result.route_tier.value,
                "cache_status": result.cache_status.value,
                "cache_similarity": result.cache_similarity,
                "cost_micro_usd": result.cost_micro_usd,
                "cost_usd": micro_usd_to_usd_str(result.cost_micro_usd),
                "saved_micro_usd": result.saved_micro_usd,
                "saved_usd": micro_usd_to_usd_str(result.saved_micro_usd),
                "gateway_overhead_ms": round(result.gateway_overhead_ms, 3),
                "fallback_used": result.fallback_used,
            },
        }
        if idempotency_key:
            await c.idempotency_service.complete(
                tenant_id=policy.tenant_id,
                idempotency_key=idempotency_key,
                response_status=200,
                response_body=response_payload,
                response_headers=result.headers,
            )
        return JSONResponse(status_code=200, content=response_payload, headers=result.headers)

    @router.post("/v1/sql/analyze")
    async def sql_analyze(
        request: Request,
        body: SqlAnalyzeRequestSchema,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        c = _container(request)
        if not authorization:
            raise UnauthorizedError("Missing Authorization Bearer header")
        policy = await c.auth_service.authenticate(authorization)
        request_id = str(getattr(request.state, "request_id", "req_unknown"))
        analysis = await c.sql_guard_service.analyze(
            policy=policy,
            sql=body.sql,
            dialect=body.dialect,
            request_id=request_id,
            feature_tag=body.feature_tag,
        )
        return {
            "request_id": analysis.request_id,
            "verdict": analysis.verdict.value,
            "dialect": analysis.dialect,
            "estimated_bytes": analysis.estimated_bytes,
            "billable_bytes": analysis.billable_bytes,
            "estimated_micro_usd": analysis.estimated_micro_usd,
            "estimated_usd": micro_usd_to_usd_str(analysis.estimated_micro_usd),
            "max_allowed_usd": micro_usd_to_usd_str(analysis.max_allowed_micro_usd),
            "violations": [
                {
                    "rule_id": v.rule_id,
                    "severity": v.severity.value,
                    "table": v.table,
                    "column": v.column,
                    "message": v.message,
                }
                for v in analysis.violations
            ],
            "suggested_rewrite": analysis.suggested_rewrite,
            "estimated_rewrite_savings_pct": analysis.estimated_rewrite_savings_pct,
        }

    @router.post("/v1/sql/execute")
    async def sql_execute(
        request: Request,
        body: SqlExecuteRequestSchema,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        c = _container(request)
        if not authorization:
            raise UnauthorizedError("Missing Authorization Bearer header")
        policy = await c.auth_service.authenticate(authorization)
        request_id = str(getattr(request.state, "request_id", "req_unknown"))
        analysis, execution = await c.sql_guard_service.execute(
            policy=policy,
            sql=body.sql,
            dialect=body.dialect,
            request_id=request_id,
            max_rows=body.max_rows,
            feature_tag=body.feature_tag,
        )
        return {
            "request_id": analysis.request_id,
            "verdict": analysis.verdict.value,
            "columns": list(execution.columns),
            "rows": [list(r) for r in execution.rows],
            "row_count": execution.row_count,
            "actual_bytes": execution.actual_bytes,
            "actual_micro_usd": execution.actual_micro_usd,
            "actual_usd": micro_usd_to_usd_str(execution.actual_micro_usd),
        }

    @router.post("/v1/admin/tenants")
    async def admin_upsert_tenant(
        request: Request,
        body: TenantUpsertRequestSchema,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
    ) -> dict[str, Any]:
        _require_admin(request, x_admin_api_key)
        c = _container(request)
        policy = TenantPolicy(
            tenant_id=body.tenant_id,
            display_name=body.display_name,
            monthly_cap_micro_usd=usd_to_micro_usd(body.monthly_cap_usd),
            rpm_limit=body.rpm_limit,
            tpm_limit=body.tpm_limit,
            max_sql_query_micro_usd=usd_to_micro_usd(body.max_sql_query_usd),
            cache_similarity_tau=body.cache_similarity_tau,
            degraded_budget_mode=body.degraded_budget_mode,
        )
        saved = await c.tenant_store.upsert_tenant(policy)
        c.auth_service.invalidate_tenant_cache(saved.tenant_id)
        return {
            "tenant_id": saved.tenant_id,
            "display_name": saved.display_name,
            "monthly_cap_micro_usd": saved.monthly_cap_micro_usd,
            "monthly_cap_usd": micro_usd_to_usd_str(saved.monthly_cap_micro_usd),
            "rpm_limit": saved.rpm_limit,
            "tpm_limit": saved.tpm_limit,
            "max_sql_query_usd": micro_usd_to_usd_str(saved.max_sql_query_micro_usd),
            "cache_similarity_tau": saved.cache_similarity_tau,
            "degraded_budget_mode": saved.degraded_budget_mode.value,
        }

    @router.post("/v1/admin/tenants/{tenant_id}/keys")
    async def admin_mint_key(
        request: Request,
        tenant_id: str,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
    ) -> dict[str, str]:
        _require_admin(request, x_admin_api_key)
        minted = await _container(request).auth_service.mint_api_key(tenant_id)
        return {
            "key_id": minted.key_id,
            "tenant_id": minted.tenant_id,
            "key_prefix": minted.key_prefix,
            "api_key": minted.plaintext_key,
        }

    @router.delete("/v1/admin/tenants/{tenant_id}/keys/{key_id}")
    async def admin_revoke_key(
        request: Request,
        tenant_id: str,
        key_id: str,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
    ) -> dict[str, Any]:
        _require_admin(request, x_admin_api_key)
        revoked = await _container(request).auth_service.revoke_api_key(
            tenant_id=tenant_id, key_id=key_id
        )
        if not revoked:
            raise NotFoundError(f"Key '{key_id}' not found for tenant '{tenant_id}'")
        return {"revoked": True, "tenant_id": tenant_id, "key_id": key_id}

    @router.post("/v1/admin/cache/purge")
    async def admin_purge_cache(
        request: Request,
        body: CachePurgeRequestSchema,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
    ) -> dict[str, Any]:
        _require_admin(request, x_admin_api_key)
        purged = await _container(request).cache_service.purge_tenant(body.tenant_id)
        return {"tenant_id": body.tenant_id, "purged_entries": purged}

    @router.delete("/v1/admin/tenants/{tenant_id}/cache")
    async def admin_delete_tenant_cache(
        request: Request,
        tenant_id: str,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
    ) -> dict[str, Any]:
        _require_admin(request, x_admin_api_key)
        purged = await _container(request).cache_service.purge_tenant(tenant_id)
        return {"tenant_id": tenant_id, "purged_entries": purged}

    @router.post("/v1/admin/ledger/flush")
    async def admin_flush_ledger(
        request: Request,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
    ) -> dict[str, int]:
        _require_admin(request, x_admin_api_key)
        written = await _container(request).ledger_worker.drain_all()
        return {"written_events": written}

    @router.get("/v1/analytics/unit-economics")
    async def analytics_unit_economics(
        request: Request,
        tenant_id: str | None = None,
        authorization: str | None = Header(default=None),
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
    ) -> dict[str, Any]:
        c = _container(request)
        effective_tenant: str | None = tenant_id
        if x_admin_api_key:
            _require_admin(request, x_admin_api_key)
        elif authorization:
            policy = await c.auth_service.authenticate(authorization)
            if tenant_id is not None and tenant_id != policy.tenant_id:
                raise ForbiddenError("Cannot query another tenant's unit economics")
            effective_tenant = policy.tenant_id
        else:
            raise UnauthorizedError("Provide either Authorization Bearer or X-Admin-API-Key")

        # Flush any pending local events before querying
        await c.ledger_worker.drain_all()
        rows = (
            await c.duckdb_warehouse.query_unit_economics(tenant_id=effective_tenant)
            if c.duckdb_warehouse is not None
            else []
        )
        total_cost_micro = sum(int(r["total_cost_micro_usd"]) for r in rows)
        total_saved_micro = sum(int(r["total_saved_micro_usd"]) for r in rows)
        return {
            "summary": {
                "total_cost_micro_usd": total_cost_micro,
                "total_cost_usd": micro_usd_to_usd_str(total_cost_micro),
                "total_saved_micro_usd": total_saved_micro,
                "total_saved_usd": micro_usd_to_usd_str(total_saved_micro),
            },
            "rows": rows,
        }

    return router
