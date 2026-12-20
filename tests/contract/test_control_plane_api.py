"""End-to-end HTTP contract tests for the Aegis FastAPI control plane and GCP wiring."""

from __future__ import annotations

import contextlib

import httpx
import pytest
from pydantic import SecretStr

from finops.adapters.local.mock_llm import MockLLMProvider
from finops.api.app import create_app
from finops.api.container import build_container
from finops.api.settings import Settings

ADMIN_KEY = "fcp_admin_contract_test_key"


def _make_app(*, llm_provider: MockLLMProvider | None = None) -> httpx.AsyncClient:
    settings = Settings(
        cloud_provider="local",
        admin_api_key=SecretStr(ADMIN_KEY),
    )
    container = build_container(settings, llm_provider=llm_provider, duckdb_path=":memory:")
    app = create_app(settings=settings, container=container)
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def _provision_tenant(
    client: httpx.AsyncClient,
    *,
    tenant_id: str,
    monthly_cap_usd: str = "10.00",
    max_sql_query_usd: str = "0.25",
) -> tuple[str, str]:
    resp = await client.post(
        "/v1/admin/tenants",
        headers={"X-Admin-API-Key": ADMIN_KEY},
        json={
            "tenant_id": tenant_id,
            "display_name": f"Tenant {tenant_id}",
            "monthly_cap_usd": monthly_cap_usd,
            "rpm_limit": 200,
            "tpm_limit": 500_000,
            "max_sql_query_usd": max_sql_query_usd,
        },
    )
    assert resp.status_code == 200
    key_resp = await client.post(
        f"/v1/admin/tenants/{tenant_id}/keys",
        headers={"X-Admin-API-Key": ADMIN_KEY},
    )
    assert key_resp.status_code == 200
    data = key_resp.json()
    return str(data["api_key"]), str(data["key_id"])


@pytest.mark.asyncio
async def test_health_ui_metrics_and_admin_lifecycle() -> None:
    async with _make_app() as client:
        assert (await client.get("/healthz")).status_code == 200
        ready = await client.get("/readyz")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"

        ui = await client.get("/")
        assert ui.status_code == 200
        assert "Aegis FinOps Control Plane" in ui.text

        # Admin auth rejects missing/wrong key
        unauth = await client.post(
            "/v1/admin/tenants",
            headers={"X-Admin-API-Key": "wrong"},
            json={
                "tenant_id": "t_bad",
                "display_name": "Bad",
                "monthly_cap_usd": "1.00",
            },
        )
        assert unauth.status_code == 401

        api_key, key_id = await _provision_tenant(client, tenant_id="tenant_life")

        # Revoke key immediately blocks subsequent calls
        rev = await client.delete(
            f"/v1/admin/tenants/tenant_life/keys/{key_id}",
            headers={"X-Admin-API-Key": ADMIN_KEY},
        )
        assert rev.status_code == 200
        denied = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert denied.status_code == 401

        metrics = await client.get("/metrics")
        assert metrics.status_code == 200
        assert "http_server_request_duration_seconds" in metrics.text


@pytest.mark.asyncio
async def test_chat_completions_cache_idempotency_failover_budget_and_sse() -> None:
    # First call triggers failover from primary (fail_next_n=1) -> fallback succeeds cleanly!
    provider = MockLLMProvider(fail_next_n=1)
    async with _make_app(llm_provider=provider) as client:
        api_key, _ = await _provision_tenant(client, tenant_id="tenant_chat")
        auth = {
            "Authorization": f"Bearer {api_key}",
            "X-FinOps-Feature-Tag": "support_bot",
        }

        # 1. Initial MISS (fails over once cleanly)
        r1 = await client.post(
            "/v1/chat/completions",
            headers={**auth, "Idempotency-Key": "idem-1"},
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "What is the standard refund policy?"}],
            },
        )
        assert r1.status_code == 200
        assert r1.headers["X-Request-Id"] == r1.headers["X-FinOps-Request-Id"]
        assert r1.headers["X-FinOps-Cache-Status"] == "MISS"
        assert r1.headers["X-FinOps-Fallback-Used"] == "true"
        assert "X-FinOps-Gateway-Overhead-Ms" in r1.headers
        assert "X-FinOps-Budget-Remaining-USD" in r1.headers

        # 2. Idempotency replay with same payload -> replayed=true
        r1_replay = await client.post(
            "/v1/chat/completions",
            headers={**auth, "Idempotency-Key": "idem-1"},
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "What is the standard refund policy?"}],
            },
        )
        assert r1_replay.status_code == 200
        assert r1_replay.headers["X-FinOps-Idempotency-Replayed"] == "true"
        assert r1_replay.json()["id"] == r1.json()["id"]

        # 3. Idempotency reuse with DIFFERENT payload -> 422
        r1_conflict = await client.post(
            "/v1/chat/completions",
            headers={**auth, "Idempotency-Key": "idem-1"},
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "Different prompt payload"}],
            },
        )
        assert r1_conflict.status_code == 422
        assert r1_conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

        # 4. Exact cache hit -> HIT_L1 and $0.000000 cost
        r2 = await client.post(
            "/v1/chat/completions",
            headers=auth,
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "What is the standard refund policy?"}],
            },
        )
        assert r2.status_code == 200
        assert r2.headers["X-FinOps-Cache-Status"] == "HIT_L1"
        assert r2.headers["X-FinOps-Cost-USD"] == "0.000000"

        # 5. Cache purge clears tenant entries (both RESTful DELETE and POST routes)
        purge = await client.delete(
            "/v1/admin/tenants/tenant_chat/cache",
            headers={"X-Admin-API-Key": ADMIN_KEY},
        )
        assert purge.status_code == 200
        assert purge.json()["purged_entries"] >= 1

        purge2 = await client.post(
            "/v1/admin/cache/purge",
            headers={"X-Admin-API-Key": ADMIN_KEY},
            json={"tenant_id": "tenant_chat"},
        )
        assert purge2.status_code == 200
        assert purge2.json()["purged_entries"] == 0

        # 6. SSE Streaming path
        r_sse = await client.post(
            "/v1/chat/completions",
            headers=auth,
            json={
                "model": "auto",
                "stream": True,
                "messages": [{"role": "user", "content": "Stream a short FinOps tip."}],
            },
        )
        assert r_sse.status_code == 200
        assert "text/event-stream" in r_sse.headers["content-type"]
        assert "data: [DONE]" in r_sse.text

        # 7. Hard budget cap ($0.00) -> HTTP 402 BUDGET_EXCEEDED
        broke_key, _ = await _provision_tenant(
            client, tenant_id="tenant_broke", monthly_cap_usd="0.000000"
        )
        r_402 = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {broke_key}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "Hello"}]},
        )
        assert r_402.status_code == 402
        assert r_402.json()["error"]["code"] == "BUDGET_EXCEEDED"


@pytest.mark.asyncio
async def test_sql_analyze_execute_block_and_unit_economics_analytics() -> None:
    async with _make_app() as client:
        api_key, _ = await _provision_tenant(
            client, tenant_id="tenant_sql", max_sql_query_usd="0.25"
        )
        auth = {"Authorization": f"Bearer {api_key}"}

        # Runaway unpartitioned SELECT * -> BLOCKED with valid rewrite
        bad = await client.post(
            "/v1/sql/analyze",
            headers=auth,
            json={
                "sql": "SELECT * FROM events WHERE DATE(event_ts) = '2026-12-01'",
                "dialect": "bigquery",
                "feature_tag": "bi_dashboard",
            },
        )
        assert bad.status_code == 200
        bad_body = bad.json()
        assert bad_body["verdict"] == "BLOCKED"
        assert bad_body["suggested_rewrite"] is not None

        # Attempting /v1/sql/execute on blocked query -> 403 SQL_POLICY_BLOCKED
        blocked_exec = await client.post(
            "/v1/sql/execute",
            headers=auth,
            json={
                "sql": "SELECT * FROM events",
                "dialect": "duckdb",
                "feature_tag": "bi_dashboard",
            },
        )
        assert blocked_exec.status_code == 403
        assert blocked_exec.json()["error"]["code"] == "SQL_POLICY_BLOCKED"

        # Valid pruned query executes against DuckDB cleanly
        good_exec = await client.post(
            "/v1/sql/execute",
            headers=auth,
            json={
                "sql": (
                    "SELECT order_id, status FROM orders "
                    "WHERE order_date >= '2026-12-01' AND order_date < '2026-12-03'"
                ),
                "dialect": "duckdb",
                "feature_tag": "bi_dashboard",
            },
        )
        assert good_exec.status_code == 200
        assert good_exec.json()["row_count"] == 3

        # Flush ledger and query unit economics
        flush = await client.post(
            "/v1/admin/ledger/flush",
            headers={"X-Admin-API-Key": ADMIN_KEY},
        )
        assert flush.status_code == 200

        econ = await client.get("/v1/analytics/unit-economics", headers=auth)
        assert econ.status_code == 200
        econ_data = econ.json()
        assert int(econ_data["summary"]["total_saved_micro_usd"]) > 0
        assert len(econ_data["rows"]) == 1

        # Cross-tenant analytics query forbidden for tenant key
        forb = await client.get(
            "/v1/analytics/unit-economics?tenant_id=other_tenant",
            headers=auth,
        )
        assert forb.status_code == 403


@pytest.mark.asyncio
async def test_stream_mid_flight_disconnect_still_settles_partial_tokens() -> None:
    settings = Settings(cloud_provider="local", admin_api_key=SecretStr(ADMIN_KEY))
    container = build_container(settings, duckdb_path=":memory:")
    from finops.domain.models import ChatMessage, ChatRequest, TenantPolicy

    policy = TenantPolicy(
        tenant_id="tenant_dc",
        display_name="Disconnect Co",
        monthly_cap_micro_usd=10_000_000,
        rpm_limit=100,
        tpm_limit=100_000,
        max_sql_query_micro_usd=500_000,
    )
    req = ChatRequest(
        tenant_id="tenant_dc",
        model="auto",
        messages=(ChatMessage(role="user", content="Write a paragraph about FinOps governance."),),
        stream=True,
    )
    stream_res = await container.gateway_service.stream(
        policy=policy, request=req, request_id="req-dc-1"
    )
    # Read only 2 chunks then close async iterator (as ASGI/Starlette does on client disconnect)
    count = 0
    async with contextlib.aclosing(stream_res.chunks) as chunks:
        async for _chunk in chunks:
            count += 1
            if count == 2:
                break

    written = await container.ledger_worker.drain_all()
    assert written == 1
    assert container.duckdb_warehouse is not None
    rows = await container.duckdb_warehouse.query_unit_economics(tenant_id="tenant_dc")
    assert len(rows) == 1
    assert rows[0]["llm_cost_micro_usd"] > 0


def test_gcp_cloud_provider_container_wiring() -> None:
    gcp_settings = Settings(
        cloud_provider="gcp",
        gcp_project_id="aegis-finops-prod",
        gcp_region="us-central1",
        admin_api_key=SecretStr(ADMIN_KEY),
    )
    container = build_container(gcp_settings)
    assert container.llm_provider.provider_name == "vertex_ai"
    assert container.warehouse.dialect == "bigquery"
