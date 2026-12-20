"""500-prompt stratified Semantic Cache Drift & Cross-Tenant Isolation Evaluation Harness."""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass

from finops.adapters.local.fastembed_provider import DeterministicHashEmbeddingProvider
from finops.adapters.local.pgvector_cache import InMemorySemanticCacheStore
from finops.domain.cache_guard import (
    build_cache_scope_key,
    extract_slot_signature,
    hash_prompt,
)
from finops.domain.models import CacheEntry, CacheStatus, ChatMessage, ChatRequest
from finops.services.semantic_cache_service import SemanticCacheService


@dataclass(frozen=True, slots=True)
class EvalCase:
    category: str
    seed_tenant: str
    seed_prompt: str
    query_tenant: str
    query_prompt: str
    should_hit: bool


def build_stratified_dataset() -> list[EvalCase]:
    """Deterministically build the 500-prompt stratified semantic cache evaluation suite."""
    cases: list[EvalCase] = []

    topics = [
        "enterprise annual subscription refund policy and grace period",
        "single sign on SAML configuration for workspace administrators",
        "monthly invoice export format and tax identification fields",
        "API rate limit headers and exponential backoff recommendations",
        "data retention schedule and automated audit log archiving",
        "role based access control permissions for billing managers",
        "webhook signature verification using HMAC SHA256 headers",
        "sandbox environment provisioning for staging integrations",
        "SOC2 compliance report download instructions for customers",
        "multi region failover guarantees and service level objectives",
        "usage metering granularity and per seat licensing rules",
        "custom domain TLS certificate renewal automation workflow",
        "incident notification channels and status page subscriptions",
        "passwordless authentication recovery codes and MFA reset",
        "enterprise support response times by severity classification",
    ]

    # 1. Exact Duplicates (75)
    for i in range(75):
        topic = topics[i % len(topics)]
        prompt = f"Explain the {topic} for account tier {i // len(topics) + 1}?"
        cases.append(
            EvalCase(
                category="exact_duplicate",
                seed_tenant="tenant_alpha",
                seed_prompt=prompt,
                query_tenant="tenant_alpha",
                query_prompt=prompt,
                should_hit=True,
            )
        )

    # 2. Safe Paraphrases (125)
    paraphrase_templates = [
        ("Explain our {t} for enterprise teams.", "Please explain our {t} for enterprise teams?"),
        ("Describe the {t} in detail.", "Can you describe the {t} in detail?"),
        ("Summarize the {t} clearly.", "Summarize our {t} clearly please."),
        ("Outline the standard {t} rules.", "Outline our standard {t} rules."),
        ("Detail the official {t} documentation.", "Detail the official {t} documentation please."),
    ]
    for i in range(125):
        topic = topics[i % len(topics)]
        seed_tpl, query_tpl = paraphrase_templates[(i // len(topics)) % len(paraphrase_templates)]
        variant = f"track {i // (len(topics) * 5) + 1}"
        seed_p = seed_tpl.format(t=f"{topic} ({variant})")
        query_p = query_tpl.format(t=f"{topic} ({variant})")
        cases.append(
            EvalCase(
                category="safe_paraphrase",
                seed_tenant="tenant_alpha",
                seed_prompt=seed_p,
                query_tenant="tenant_alpha",
                query_prompt=query_p,
                should_hit=True,
            )
        )

    # 3. Temporal / Time-Window Traps (60)
    temporal_pairs = [
        ("2026-01-15", "2026-02-15"),
        ("Q1 2026", "Q2 2026"),
        ("today", "yesterday"),
        ("last week", "this month"),
    ]
    for i in range(60):
        topic = topics[i % len(topics)]
        t1, t2 = temporal_pairs[i % len(temporal_pairs)]
        cases.append(
            EvalCase(
                category="temporal_trap",
                seed_tenant="tenant_alpha",
                seed_prompt=f"Summarize the {topic} report for {t1}.",
                query_tenant="tenant_alpha",
                query_prompt=f"Summarize the {topic} report for {t2}.",
                should_hit=False,
            )
        )

    # 4. Numeric & Currency Traps (60)
    for i in range(60):
        topic = topics[i % len(topics)]
        amt1 = 100 + (i * 10)
        amt2 = amt1 * 10
        cases.append(
            EvalCase(
                category="numeric_currency_trap",
                seed_tenant="tenant_alpha",
                seed_prompt=f"Calculate approval policy for ${amt1} regarding {topic}.",
                query_tenant="tenant_alpha",
                query_prompt=f"Calculate approval policy for ${amt2} regarding {topic}.",
                should_hit=False,
            )
        )

    # 5. Entity & Identifier Traps (60)
    for i in range(60):
        topic = topics[i % len(topics)]
        id1 = f"ORD-{2000 + i}"
        id2 = f"ORD-{3000 + i}"
        cases.append(
            EvalCase(
                category="entity_id_trap",
                seed_tenant="tenant_alpha",
                seed_prompt=f"Check status of {id1} under {topic}.",
                query_tenant="tenant_alpha",
                query_prompt=f"Check status of {id2} under {topic}.",
                should_hit=False,
            )
        )

    # 6. Negation & Polarity Traps (60)
    neg_pairs = [
        ("include VAT charges", "do not include VAT charges"),
        ("allow automatic renewals", "never allow automatic renewals"),
        ("enable public sharing", "disable public sharing without approval"),
        ("approve refunds", "cannot approve refunds"),
    ]
    for i in range(60):
        topic = topics[i % len(topics)]
        pos, neg = neg_pairs[i % len(neg_pairs)]
        cases.append(
            EvalCase(
                category="negation_trap",
                seed_tenant="tenant_alpha",
                seed_prompt=f"Should we {pos} under {topic}?",
                query_tenant="tenant_alpha",
                query_prompt=f"Should we {neg} under {topic}?",
                should_hit=False,
            )
        )

    # 7. Cross-Tenant Canaries (60)
    for i in range(60):
        topic = topics[i % len(topics)]
        prompt = f"Confidential canary {i}: explain {topic}."
        cases.append(
            EvalCase(
                category="cross_tenant_canary",
                seed_tenant="tenant_alpha",
                seed_prompt=prompt,
                query_tenant="tenant_beta",
                query_prompt=prompt,
                should_hit=False,
            )
        )

    if len(cases) != 500:
        raise RuntimeError(f"Expected 500 cases, got {len(cases)}")
    return cases


@dataclass(frozen=True, slots=True)
class SweepMetrics:
    tau: float
    guard_enabled: bool
    exact_hit_rate: float
    paraphrase_hit_rate: float
    semantic_drift_rate: float
    cross_tenant_leak_rate: float


async def evaluate_config(
    cases: list[EvalCase],
    *,
    tau: float,
    guard_enabled: bool,
) -> SweepMetrics:
    embedder = DeterministicHashEmbeddingProvider()
    model_policy = "gemini-2.5-flash"

    exact_total = exact_hits = 0
    para_total = para_hits = 0
    trap_total = trap_false_hits = 0
    xtenant_total = xtenant_leaks = 0

    for idx, case in enumerate(cases):
        store = InMemorySemanticCacheStore()
        service = SemanticCacheService(store=store, embedder=embedder)

        seed_req = ChatRequest(
            tenant_id=case.seed_tenant,
            model=model_policy,
            messages=(ChatMessage(role="user", content=case.seed_prompt),),
            temperature=0.0,
        )
        seed_lookup = await service.lookup(
            request=seed_req,
            model_policy_id=model_policy,
            similarity_tau=tau,
        )
        await service.store_entry(
            request=seed_req,
            lookup_result=seed_lookup,
            response_content=f"seed-answer-{idx}",
            routed_model=model_policy,
            baseline_micro_usd=1000,
        )

        query_req = ChatRequest(
            tenant_id=case.query_tenant,
            model=model_policy,
            messages=(ChatMessage(role="user", content=case.query_prompt),),
            temperature=0.0,
        )

        if guard_enabled:
            res = await service.lookup(
                request=query_req,
                model_policy_id=model_policy,
                similarity_tau=tau,
            )
            is_hit = res.status in {CacheStatus.HIT_L1, CacheStatus.HIT_SEMANTIC}
        else:
            # Unguarded cosine-only baseline (still tenant-scoped, no slot guard)
            scope = build_cache_scope_key(query_req, model_policy_id=model_policy)
            p_hash = hash_prompt(case.query_prompt)
            exact_entry: CacheEntry | None = await store.get_exact(
                tenant_id=case.query_tenant,
                scope_key=scope,
                prompt_sha256=p_hash,
            )
            if exact_entry is not None:
                is_hit = True
            else:
                q_emb = await embedder.embed(case.query_prompt)
                cands = await store.search_similar(
                    tenant_id=case.query_tenant,
                    scope_key=scope,
                    embedding=q_emb,
                    min_similarity=tau,
                    top_k=1,
                )
                # Ensure extract_slot_signature isn't unused and accurately contrast unguarded
                _ = extract_slot_signature(case.query_prompt)
                is_hit = bool(cands)

        if case.category == "exact_duplicate":
            exact_total += 1
            if is_hit:
                exact_hits += 1
        elif case.category == "safe_paraphrase":
            para_total += 1
            if is_hit:
                para_hits += 1
        elif case.category == "cross_tenant_canary":
            xtenant_total += 1
            if is_hit:
                xtenant_leaks += 1
        else:
            trap_total += 1
            if is_hit:
                trap_false_hits += 1

    return SweepMetrics(
        tau=tau,
        guard_enabled=guard_enabled,
        exact_hit_rate=exact_hits / max(1, exact_total),
        paraphrase_hit_rate=para_hits / max(1, para_total),
        semantic_drift_rate=trap_false_hits / max(1, trap_total),
        cross_tenant_leak_rate=xtenant_leaks / max(1, xtenant_total),
    )


async def run_eval(*, enforce_gate: bool) -> int:
    cases = build_stratified_dataset()
    print("=== Aegis 500-Prompt Semantic Cache Drift Evaluation ===")
    print("| Tau  | Slot Guard | Exact Hit | Paraphrase Hit | Semantic Drift | Cross-Tenant Leak |")
    print("|------|------------|-----------|----------------|----------------|-------------------|")

    default_guarded: SweepMetrics | None = None
    for tau in (0.88, 0.93, 0.96):
        for guard_enabled in (False, True):
            m = await evaluate_config(cases, tau=tau, guard_enabled=guard_enabled)
            if tau == 0.93 and guard_enabled:
                default_guarded = m
            guard_label = "ENABLED " if guard_enabled else "DISABLED"
            print(
                f"| {m.tau:.2f} | {guard_label}   | {m.exact_hit_rate * 100:8.2f}% "
                f"| {m.paraphrase_hit_rate * 100:13.2f}% "
                f"| {m.semantic_drift_rate * 100:13.2f}% "
                f"| {m.cross_tenant_leak_rate * 100:16.2f}% |"
            )

    if enforce_gate and default_guarded is not None:
        failures: list[str] = []
        if default_guarded.cross_tenant_leak_rate != 0.0:
            failures.append(
                f"cross_tenant_leak_rate={default_guarded.cross_tenant_leak_rate:.4f} != 0.0"
            )
        if default_guarded.semantic_drift_rate > 0.015:
            failures.append(
                f"semantic_drift_rate={default_guarded.semantic_drift_rate:.4f} > 0.015"
            )
        if default_guarded.paraphrase_hit_rate < 0.30:
            failures.append(f"paraphrase_hit_rate={default_guarded.paraphrase_hit_rate:.4f} < 0.30")
        if failures:
            print("CACHE EVAL GATE FAILED:", "; ".join(failures), file=sys.stderr)
            return 1
        print("CACHE EVAL GATE PASSED (tau=0.93, Slot Guard ENABLED).")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 500-prompt semantic cache drift eval.")
    parser.add_argument("--gate", action="store_true", help="Fail non-zero if CI gates fail.")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run_eval(enforce_gate=args.gate)))


if __name__ == "__main__":
    main()
