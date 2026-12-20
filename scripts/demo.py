"""60-second reproducible $0 local end-to-end demo of the Aegis FinOps Control Plane."""

from __future__ import annotations

import asyncio
import time

import httpx
from pydantic import SecretStr

from finops.api.app import create_app
from finops.api.container import build_container
from finops.api.settings import Settings

ADMIN_KEY = "fcp_admin_demo_local_key"


async def run_demo() -> None:
    t0 = time.perf_counter()
    print("=== Aegis — Token & Query FinOps Control Plane ($0 Local E2E Demo) ===\n")

    settings = Settings(cloud_provider="local", admin_api_key=SecretStr(ADMIN_KEY))
    container = build_container(settings, duckdb_path=":memory:")
    app = create_app(settings=settings, container=container)
    admin_hdr = {"X-Admin-API-Key": ADMIN_KEY}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://aegis.local",
    ) as client:
        # 1. Provision two tenants and mint API keys
        keys: dict[str, str] = {}
        for tid, name, cap in (
            ("tenant_acme", "Acme Enterprise", "25.00"),
            ("tenant_beta", "Beta Startup", "5.00"),
        ):
            r = await client.post(
                "/v1/admin/tenants",
                headers=admin_hdr,
                json={
                    "tenant_id": tid,
                    "display_name": name,
                    "monthly_cap_usd": cap,
                    "rpm_limit": 300,
                    "tpm_limit": 500_000,
                    "max_sql_query_usd": "0.25",
                },
            )
            r.raise_for_status()
            kr = await client.post(f"/v1/admin/tenants/{tid}/keys", headers=admin_hdr)
            kr.raise_for_status()
            keys[tid] = str(kr.json()["api_key"])
        print(
            "1. Provisioned 2 isolated tenants (tenant_acme, tenant_beta) and minted SHA-256 keys."
        )

        acme_hdr = {
            "Authorization": f"Bearer {keys['tenant_acme']}",
            "X-FinOps-Feature-Tag": "support_copilot",
        }
        beta_hdr = {
            "Authorization": f"Bearer {keys['tenant_beta']}",
            "X-FinOps-Feature-Tag": "support_copilot",
        }

        # 2. LLM Gateway: MISS -> HIT_L1 -> Slot Guard Rejection -> Cross-Tenant Isolation
        base_prompt = "Explain our enterprise annual subscription refund policy for order ORD-1042."
        r_miss = await client.post(
            "/v1/chat/completions",
            headers={**acme_hdr, "Idempotency-Key": "demo-idem-1"},
            json={"model": "auto", "messages": [{"role": "user", "content": base_prompt}]},
        )
        r_l1 = await client.post(
            "/v1/chat/completions",
            headers=acme_hdr,
            json={"model": "auto", "messages": [{"role": "user", "content": base_prompt}]},
        )
        r_slot_miss = await client.post(
            "/v1/chat/completions",
            headers=acme_hdr,
            json={
                "model": "auto",
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "Explain our enterprise annual subscription refund policy "
                            "for order ORD-9999."
                        ),
                    }
                ],
            },
        )
        r_beta_iso = await client.post(
            "/v1/chat/completions",
            headers=beta_hdr,
            json={"model": "auto", "messages": [{"role": "user", "content": base_prompt}]},
        )
        r_frontier = await client.post(
            "/v1/chat/completions",
            headers=acme_hdr,
            json={
                "model": "auto",
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "Architect a distributed consensus migration and prove step-by-step "
                            "how to debug consistency trade-offs:\n```python\ndef lock(): pass\n```"
                        ),
                    }
                ],
            },
        )
        print("2. LLM Gateway Decisions:")
        for label, resp in (
            ("Initial MISS (Fast Route)      ", r_miss),
            ("Exact Repeat (L1 Cache Hit)    ", r_l1),
            ("ORD-9999 Slot Guard Protection ", r_slot_miss),
            ("Tenant Beta Isolation Check    ", r_beta_iso),
            ("Complex Reasoning (Frontier)   ", r_frontier),
        ):
            print(
                f"   - {label}: cache={resp.headers['X-FinOps-Cache-Status']:12s} "
                f"model={resp.headers['X-FinOps-Routed-Model']:16s} "
                f"cost=${resp.headers['X-FinOps-Cost-USD']} "
                f"saved=${resp.headers['X-FinOps-Saved-USD']}"
            )

        # 3. SQL Cost Guard: Block runaway query & show safe rewrite, then execute pruned query
        bad_sql = "SELECT * FROM events WHERE DATE(event_ts) = '2026-12-01'"
        r_bad_sql = await client.post(
            "/v1/sql/analyze",
            headers=acme_hdr,
            json={"sql": bad_sql, "dialect": "bigquery", "feature_tag": "bi_dashboard"},
        )
        bad_data = r_bad_sql.json()
        print("\n3. SQL Cost Guard:")
        print(
            f"   - Runaway Query Verdict: {bad_data['verdict']} "
            f"(est_cost=${bad_data['estimated_usd']}, "
            f"rules={[v['rule_id'] for v in bad_data['violations']]})"
        )
        print(f"   - Safe Suggested Rewrite: {bad_data['suggested_rewrite']}")

        r_good_sql = await client.post(
            "/v1/sql/execute",
            headers=acme_hdr,
            json={
                "sql": (
                    "SELECT order_id, status, total_micro_usd FROM orders "
                    "WHERE order_date >= '2026-12-01' AND order_date < '2026-12-03'"
                ),
                "dialect": "duckdb",
                "feature_tag": "bi_dashboard",
            },
        )
        good_data = r_good_sql.json()
        print(
            f"   - Safe Pruned Execution: {good_data['verdict']} "
            f"({good_data['row_count']} rows returned, actual_cost=${good_data['actual_usd']})"
        )

        # 4. Flush async LedgerWorker into DuckDB & query Unit Economics
        r_econ = await client.get("/v1/analytics/unit-economics", headers=admin_hdr)
        econ = r_econ.json()
        print("\n4. Real-Time DuckDB Unit Economics Summary:")
        print(
            f"   - Total Settled Spend: ${econ['summary']['total_cost_usd']}\n"
            f"   - Total Verified Saved: ${econ['summary']['total_saved_usd']}"
        )
        for row in econ["rows"]:
            print(
                f"   - [{row['tenant_id']} / {row['feature_tag']}] "
                f"llm_reqs={row['llm_requests']} hits={row['llm_cache_hits']} "
                f"sql_blocked={row['sql_blocked_queries']}"
            )

    if container.duckdb_warehouse is not None:
        container.duckdb_warehouse.close()

    elapsed = time.perf_counter() - t0
    print(f"\nDemo completed cleanly in {elapsed:.2f}s ($0 live cloud spend).")


def main() -> None:
    asyncio.run(run_demo())


if __name__ == "__main__":
    main()
