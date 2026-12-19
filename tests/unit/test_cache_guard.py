from __future__ import annotations

import time

from finops.domain.cache_guard import (
    build_cache_scope_key,
    extract_final_user_prompt,
    extract_slot_signature,
    hash_prompt,
    is_cache_eligible,
    slots_match,
)
from finops.domain.models import CacheControlMode, ChatMessage, ChatRequest


def _req(
    *,
    tenant_id: str = "acme-prod",
    messages: tuple[ChatMessage, ...] = (
        ChatMessage(role="user", content="How do I rotate keys?"),
    ),
    temperature: float = 0.0,
    has_tools: bool = False,
    cache_control: CacheControlMode = CacheControlMode.DEFAULT,
) -> ChatRequest:
    return ChatRequest(
        tenant_id=tenant_id,
        model="auto",
        messages=messages,
        temperature=temperature,
        has_tools=has_tools,
        cache_control=cache_control,
    )


def test_cache_eligibility_bypasses_high_temperature_tools_and_no_cache() -> None:
    assert is_cache_eligible(_req(temperature=0.0)) == (True, None)
    assert is_cache_eligible(_req(temperature=0.3)) == (True, None)
    assert is_cache_eligible(_req(temperature=0.7)) == (False, "high_temperature")
    assert is_cache_eligible(_req(has_tools=True)) == (False, "tools_enabled")
    assert is_cache_eligible(_req(cache_control=CacheControlMode.NO_CACHE)) == (
        False,
        "cache_control_no_cache",
    )


def test_scope_key_isolates_tenants_system_prompts_and_multi_turn_threads() -> None:
    k_a = build_cache_scope_key(_req(tenant_id="tenant-a"), model_policy_id="auto-v1")
    k_b = build_cache_scope_key(_req(tenant_id="tenant-b"), model_policy_id="auto-v1")
    assert k_a != k_b

    sys_1 = _req(
        messages=(
            ChatMessage(role="system", content="You answer for Billing."),
            ChatMessage(role="user", content="Explain refunds"),
        )
    )
    sys_2 = _req(
        messages=(
            ChatMessage(role="system", content="You answer for Legal."),
            ChatMessage(role="user", content="Explain refunds"),
        )
    )
    assert build_cache_scope_key(sys_1, model_policy_id="auto-v1") != build_cache_scope_key(
        sys_2, model_policy_id="auto-v1"
    )

    thread_1 = _req(
        messages=(
            ChatMessage(role="user", content="My plan is Pro."),
            ChatMessage(role="assistant", content="Got it."),
            ChatMessage(role="user", content="What is my limit?"),
        )
    )
    thread_2 = _req(
        messages=(
            ChatMessage(role="user", content="My plan is Enterprise."),
            ChatMessage(role="assistant", content="Got it."),
            ChatMessage(role="user", content="What is my limit?"),
        )
    )
    assert build_cache_scope_key(thread_1, model_policy_id="auto-v1") != build_cache_scope_key(
        thread_2, model_policy_id="auto-v1"
    )
    assert extract_final_user_prompt(thread_1) == "What is my limit?"
    assert hash_prompt("  Hello   WORLD ") == hash_prompt("hello world")


def test_slot_guard_rejects_temporal_numeric_entity_and_negation_traps() -> None:
    adversarial_pairs = [
        ("Summarize Q3 2026 revenue", "Summarize Q4 2026 revenue", "slot_mismatch:temporal"),
        ("Show spend for last 7 days", "Show spend for last 30 days", "slot_mismatch:temporal"),
        (
            "Refund policy for orders over $50",
            "Refund policy for orders over $500",
            "slot_mismatch:numeric",
        ),
        ("List the top 5 accounts", "List the top 10 accounts", "slot_mismatch:numeric"),
        (
            "Check status of order ORD-1042",
            "Check status of order ORD-1043",
            "slot_mismatch:identifiers",
        ),
        ("Show churn for Acme Corp", "Show churn for Globex Corp", "slot_mismatch:identifiers"),
        (
            "Should we enable MFA for guests?",
            "Should we NOT enable MFA for guests?",
            "slot_mismatch:negation",
        ),
    ]
    for p1, p2, expected_reason in adversarial_pairs:
        ok, reason = slots_match(extract_slot_signature(p1), extract_slot_signature(p2))
        assert ok is False, f"Expected mismatch for ({p1!r}, {p2!r})"
        assert reason == expected_reason


def test_slot_guard_allows_true_paraphrases_and_runs_under_1ms() -> None:
    sig1 = extract_slot_signature("How do I rotate my API key in production?")
    sig2 = extract_slot_signature("Steps to regenerate my API token in production?")
    assert slots_match(sig1, sig2) == (True, None)

    start = time.perf_counter()
    for _ in range(100):
        slots_match(
            extract_slot_signature("Summarize Q3 2026 spend over $500 for ORD-1042"),
            extract_slot_signature("Give me Q3 2026 spend above $500 for ORD-1042"),
        )
    avg_ms = ((time.perf_counter() - start) * 1000.0) / 100.0
    assert avg_ms < 1.0
