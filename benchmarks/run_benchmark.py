"""Reproducible 5,000-request replay benchmark generating benchmarks/RESULTS.md."""

from __future__ import annotations

import argparse
import asyncio
import math
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from pydantic import SecretStr

from finops.api.container import build_container
from finops.api.settings import Settings
from finops.domain.errors import BudgetExceededError
from finops.domain.models import (
    CacheStatus,
    ChatMessage,
    ChatRequest,
    SqlVerdict,
    TenantPolicy,
    micro_usd_to_usd_str,
)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


class _DeterministicPrng:
    """Deterministic LCG PRNG for reproducible synthetic benchmark replay (non-crypto)."""

    def __init__(self, seed: int) -> None:
        self._state = (seed & 0x7FFFFFFF) or 1

    def unit(self) -> float:
        self._state = (1103515245 * self._state + 12345) & 0x7FFFFFFF
        return self._state / 0x80000000


def _fmt_bucket_row(label: str, vals: list[float]) -> str:
    p50 = _percentile(vals, 50.0)
    p95 = _percentile(vals, 95.0)
    p99 = _percentile(vals, 99.0)
    return f"| {label} | {len(vals):,} | {p50:.2f} | {p95:.2f} | {p99:.2f} |"


async def run_benchmark(
    *,
    total_requests: int,
    seed: int,
    max_p95_ms: float,
    output_path: Path,
) -> int:
    prng = _DeterministicPrng(seed)
    settings = Settings(
        cloud_provider="local",
        admin_api_key=SecretStr("fcp_admin_benchmark_local"),
    )
    container = build_container(settings, duckdb_path=":memory:")

    tenants = [
        TenantPolicy(
            tenant_id=f"tenant_{i}",
            display_name=f"Tenant {i}",
            monthly_cap_micro_usd=500_000_000,
            rpm_limit=100_000,
            tpm_limit=100_000_000,
            max_sql_query_micro_usd=500_000,
            cache_similarity_tau=0.93,
        )
        for i in range(1, 5)
    ]
    tight_tenant = TenantPolicy(
        tenant_id="tenant_budget_stress",
        display_name="Budget Stress Tenant",
        monthly_cap_micro_usd=1_500,
        rpm_limit=100_000,
        tpm_limit=100_000_000,
        max_sql_query_micro_usd=500_000,
    )
    for t in (*tenants, tight_tenant):
        await container.tenant_store.upsert_tenant(t)

    faq_prompts = [
        "Explain our enterprise annual subscription refund policy and grace period.",
        "How do workspace admins configure SAML single sign on?",
        "What fields are included in monthly invoice CSV exports?",
        "How do we verify HMAC SHA256 webhook signatures?",
        "Where can customers download the latest SOC2 Type II report?",
        "How do API rate limit headers and Retry-After work?",
        "What is the automated audit log retention schedule?",
        "How do we rotate tenant API keys with zero downtime?",
    ]
    faq_paraphrases = [
        "Please explain our enterprise annual subscription refund policy and grace period?",
        "How do workspace admins configure SAML single sign on please?",
        "What fields are included in our monthly invoice CSV exports?",
        "How can we verify HMAC SHA256 webhook signatures?",
        "Where can customers download our latest SOC2 Type II report?",
        "How do API rate limit headers and Retry-After work please?",
        "What is our automated audit log retention schedule?",
        "How do we rotate tenant API keys with zero downtime please?",
    ]
    simple_prompts = [
        "Classify this ticket into billing, auth, or infra: invoice pdf failed.",
        "Extract the region from: customer deployed in us-central1 yesterday.",
        "Return a one-line summary of HTTP 429 status code.",
        "Convert 250000 micro-USD into USD.",
    ]
    complex_prompts = [
        (
            "Architect a distributed multi-region consensus migration and prove step-by-step "
            "how to debug consistency trade-offs with SQL locking:\n"
            "```python\ndef lock(): pass\n```"
        ),
        (
            "Perform a deep security audit and threat model comparing OAuth2 PKCE vs mTLS "
            "and design an incremental zero-downtime refactor strategy."
        ),
    ]

    llm_total = int(total_requests * 0.90)
    sql_total = total_requests - llm_total
    burst_count = max(25, int(llm_total * 0.05))
    stress_count = max(10, int(llm_total * 0.05))
    normal_llm = llm_total - burst_count - stress_count

    latencies_by_bucket: dict[str, list[float]] = {
        "HIT_L1": [],
        "HIT_SEMANTIC": [],
        "MISS": [],
        "SQL_ANALYZE": [],
    }
    all_overheads: list[float] = []

    llm_baseline_micro = 0
    llm_actual_micro = 0
    cache_saved_micro = 0
    router_saved_micro = 0
    sql_baseline_micro = 0
    sql_actual_micro = 0
    sql_saved_micro = 0
    budget_rejections = 0
    cache_hits = 0
    llm_completed = 0
    sql_blocked = 0

    wall_start = time.perf_counter()

    # 1. Mixed LLM workload
    for i in range(normal_llm):
        policy = tenants[i % len(tenants)]
        r = prng.unit()
        if r < 0.40:
            idx = int((prng.unit() ** 2) * len(faq_prompts))
            prompt = faq_prompts[idx] if prng.unit() < 0.65 else faq_paraphrases[idx]
            feature = "support_faq"
        elif r < 0.78:
            prompt = f"{simple_prompts[i % len(simple_prompts)]} (item {i})"
            feature = "triage_classifier"
        else:
            prompt = f"{complex_prompts[i % len(complex_prompts)]} (case {i})"
            feature = "architecture_copilot"

        req = ChatRequest(
            tenant_id=policy.tenant_id,
            model="auto",
            messages=(ChatMessage(role="user", content=prompt),),
            temperature=0.0,
            feature_tag=feature,
        )
        res = await container.gateway_service.complete(
            policy=policy,
            request=req,
            request_id=f"bench-llm-{i}",
        )
        llm_completed += 1
        llm_baseline_micro += res.baseline_micro_usd
        llm_actual_micro += res.cost_micro_usd
        all_overheads.append(res.gateway_overhead_ms)

        if res.cache_status in {CacheStatus.HIT_L1, CacheStatus.HIT_SEMANTIC}:
            cache_hits += 1
            cache_saved_micro += res.saved_micro_usd
            latencies_by_bucket[res.cache_status.value].append(res.gateway_overhead_ms)
        else:
            router_saved_micro += res.saved_micro_usd
            latencies_by_bucket["MISS"].append(res.gateway_overhead_ms)

    # 2. Concurrent Cache Stampede Burst
    before_calls = getattr(container.llm_provider, "call_count", 0)
    wave_size = 25
    waves = max(1, burst_count // wave_size)
    burst_sent = 0
    for w in range(waves):
        burst_prompt = f"Stampede burst wave {w}: explain enterprise SLA uptime credits."
        policy = tenants[w % len(tenants)]
        burst_reqs = [
            container.gateway_service.complete(
                policy=policy,
                request=ChatRequest(
                    tenant_id=policy.tenant_id,
                    model="auto",
                    messages=(ChatMessage(role="user", content=burst_prompt),),
                    temperature=0.0,
                    feature_tag="stampede_burst",
                ),
                request_id=f"bench-burst-{w}-{j}",
            )
            for j in range(wave_size)
        ]
        burst_results = await asyncio.gather(*burst_reqs)
        burst_sent += len(burst_results)
        for res in burst_results:
            llm_completed += 1
            llm_baseline_micro += res.baseline_micro_usd
            llm_actual_micro += res.cost_micro_usd
            all_overheads.append(res.gateway_overhead_ms)
            if res.cache_status in {CacheStatus.HIT_L1, CacheStatus.HIT_SEMANTIC}:
                cache_hits += 1
                cache_saved_micro += res.saved_micro_usd
                latencies_by_bucket["HIT_L1"].append(res.gateway_overhead_ms)
            else:
                router_saved_micro += res.saved_micro_usd
                latencies_by_bucket["MISS"].append(res.gateway_overhead_ms)
    after_calls = getattr(container.llm_provider, "call_count", 0)
    stampede_upstream_calls = max(1, after_calls - before_calls)

    # 3. Hard Budget Cap Stress Requests
    stress_spent = 0
    for i in range(stress_count):
        req = ChatRequest(
            tenant_id=tight_tenant.tenant_id,
            model="auto",
            messages=(ChatMessage(role="user", content=f"Unique stress prompt {i}"),),
            temperature=0.0,
            feature_tag="budget_stress",
        )
        try:
            res = await container.gateway_service.complete(
                policy=tight_tenant,
                request=req,
                request_id=f"bench-stress-{i}",
            )
            stress_spent += res.cost_micro_usd
            llm_completed += 1
            llm_baseline_micro += res.baseline_micro_usd
            llm_actual_micro += res.cost_micro_usd
        except BudgetExceededError:
            budget_rejections += 1
    budget_overrun_micro = max(0, stress_spent - tight_tenant.monthly_cap_micro_usd)

    # 4. SQL Cost Guard Workload
    valid_sql = (
        "SELECT order_id, status FROM orders "
        "WHERE order_date >= '2026-12-01' AND order_date < '2026-12-02'"
    )
    runaway_sqls = [
        "SELECT * FROM events WHERE DATE(event_ts) = '2026-12-01'",
        "SELECT event_id, tenant_id FROM events WHERE tenant_id = 'tenant_1'",
        "SELECT e.event_id, d.display_name FROM events e CROSS JOIN dim_tenants d "
        "WHERE e.event_ts >= '2026-12-01 00:00:00' AND e.event_ts < '2026-12-02 00:00:00'",
    ]
    for i in range(sql_total):
        policy = tenants[i % len(tenants)]
        sql = valid_sql if (i % 10) < 7 else runaway_sqls[i % len(runaway_sqls)]
        t0 = time.perf_counter()
        analysis = await container.sql_guard_service.analyze(
            policy=policy,
            sql=sql,
            dialect="bigquery",
            request_id=f"bench-sql-{i}",
            feature_tag="bi_analytics",
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies_by_bucket["SQL_ANALYZE"].append(elapsed_ms)
        all_overheads.append(elapsed_ms)
        sql_baseline_micro += analysis.estimated_micro_usd
        if analysis.verdict is SqlVerdict.BLOCKED:
            sql_blocked += 1
            sql_saved_micro += analysis.estimated_micro_usd
        else:
            sql_actual_micro += analysis.estimated_micro_usd

    # 5. Flush async LedgerWorker into DuckDB and verify exact reconciliation
    await container.ledger_worker.drain_all()
    if container.duckdb_warehouse is None:
        raise RuntimeError("Local DuckDB warehouse was not initialized")
    econ_rows = await container.duckdb_warehouse.query_unit_economics()
    ledger_llm_cost = sum(int(r["llm_cost_micro_usd"]) for r in econ_rows)
    recon_delta_micro = abs(ledger_llm_cost - llm_actual_micro)
    container.duckdb_warehouse.close()

    wall_s = time.perf_counter() - wall_start
    overall_p95 = _percentile(all_overheads, 95.0)
    total_baseline = llm_baseline_micro + sql_baseline_micro
    total_actual = llm_actual_micro + sql_actual_micro
    total_saved = cache_saved_micro + router_saved_micro + sql_saved_micro
    savings_pct = (total_saved / total_baseline * 100.0) if total_baseline > 0 else 0.0
    cache_hit_rate = (cache_hits / max(1, llm_completed)) * 100.0
    stampede_ratio = stampede_upstream_calls / max(1, burst_sent)

    now_utc = datetime.now(tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    rps = total_requests / max(0.001, wall_s)
    base_str = micro_usd_to_usd_str(total_baseline)
    act_str = micro_usd_to_usd_str(total_actual)
    cache_str = micro_usd_to_usd_str(cache_saved_micro)
    router_str = micro_usd_to_usd_str(router_saved_micro)
    sql_str = micro_usd_to_usd_str(sql_saved_micro)
    saved_str = micro_usd_to_usd_str(total_saved)
    overrun_str = micro_usd_to_usd_str(budget_overrun_micro)
    delta_str = micro_usd_to_usd_str(recon_delta_micro)

    lines = [
        "# Aegis FinOps Control Plane — Replay Benchmark Results",
        "",
        f"- **Generated:** `{now_utc}`",
        f"- **Deterministic Seed:** `{seed}`",
        f"- **Total Requests:** `{total_requests:,}` ({llm_total:,} LLM + {sql_total:,} SQL)",
        f"- **Wall-Clock Duration:** `{wall_s:.2f}s` (`{rps:.1f} req/s`)",
        f"- **Overhead p95:** `{overall_p95:.2f} ms` (Gate: `<= {max_p95_ms:.1f} ms`)",
        "",
        "## 1. Control-Plane Latency Breakdown (ms)",
        "",
        "| Path | Count | p50 (ms) | p95 (ms) | p99 (ms) |",
        "|------|------:|---------:|---------:|---------:|",
        _fmt_bucket_row("`HIT_L1` (Exact / Single-Flight)", latencies_by_bucket["HIT_L1"]),
        _fmt_bucket_row("`HIT_SEMANTIC` (Guarded L2 Vector)", latencies_by_bucket["HIT_SEMANTIC"]),
        _fmt_bucket_row("`MISS` (Budget + Cache + Route)", latencies_by_bucket["MISS"]),
        _fmt_bucket_row("`SQL_ANALYZE` (AST + Scan Estimate)", latencies_by_bucket["SQL_ANALYZE"]),
        "",
        "## 2. Financial Savings Breakdown (Exact Integer Micro-USD -> USD)",
        "",
        "| Metric | Amount (USD) | Share / Notes |",
        "|--------|-------------:|---------------|",
        f"| Baseline Unoptimized LLM + SQL Spend | `${base_str}` | Frontier LLM + unguarded SQL |",
        f"| Actual Settled Spend with Aegis | `${act_str}` | Exact integer micro-USD settlement |",
        (
            f"| Savings — Semantic Cache (`{cache_hit_rate:.1f}%` hit rate) | "
            f"`${cache_str}` | L1 exact + guarded L2 + single-flight |"
        ),
        (
            f"| Savings — Complexity Smart Router | "
            f"`${router_str}` | Fast tier (`gemini-2.5-flash`) |"
        ),
        (
            f"| Savings — Blocked Runaway SQL (`{sql_blocked}` blocked) | "
            f"`${sql_str}` | Unpartitioned, non-sargable, `SELECT *` |"
        ),
        (
            f"| **Total Verified Savings** | **`${saved_str}`** | "
            f"**`{savings_pct:.2f}%` total cost reduction** |"
        ),
        "",
        "## 3. Reliability & Financial Accuracy Proof",
        "",
        "| Guarantee | Measured Result | Target |",
        "|-----------|----------------:|-------:|",
        (
            f"| Stampede Coalescing Ratio (`upstream / burst`) | "
            f"`{stampede_upstream_calls}/{burst_sent}` (`{stampede_ratio:.3f}`) | `<= 0.100` |"
        ),
        f"| Hard Budget Cap Rejections (`HTTP 402`) | `{budget_rejections}` | Enforced |",
        f"| Hard Budget Overrun Amount | `${overrun_str}` | `$0.000000` |",
        f"| Ledger vs. DuckDB Reconciliation Delta | `${delta_str}` | `$0.000000` |",
        "",
    ]

    def _write_report() -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text("\n".join(lines), encoding="utf-8")

    await asyncio.to_thread(_write_report)
    print(f"Benchmark complete ({total_requests:,} reqs in {wall_s:.2f}s) -> {output_path}")
    print(
        f"p95={overall_p95:.2f}ms | savings={savings_pct:.2f}% (${saved_str}) | delta=${delta_str}"
    )

    if overall_p95 > max_p95_ms:
        print(
            f"BENCHMARK GATE FAILED: p95 {overall_p95:.2f}ms > {max_p95_ms:.1f}ms", file=sys.stderr
        )
        return 1
    if budget_overrun_micro > 0:
        print(f"BENCHMARK GATE FAILED: overrun {budget_overrun_micro} micro-USD", file=sys.stderr)
        return 1
    if recon_delta_micro != 0:
        print(f"BENCHMARK GATE FAILED: recon delta {recon_delta_micro}", file=sys.stderr)
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Aegis replay benchmark.")
    parser.add_argument("--requests", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-p95-ms", type=float, default=35.0)
    parser.add_argument("--output", type=Path, default=Path("benchmarks/RESULTS.md"))
    args = parser.parse_args()
    raise SystemExit(
        asyncio.run(
            run_benchmark(
                total_requests=args.requests,
                seed=args.seed,
                max_p95_ms=args.max_p95_ms,
                output_path=args.output,
            )
        )
    )


if __name__ == "__main__":
    main()
