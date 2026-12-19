"""Hexagonal Protocol interfaces decoupling core services from local/GCP adapters."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from finops.domain.models import (
    BudgetReservation,
    CacheCandidate,
    CacheEntry,
    ChatRequest,
    ChatResponse,
    ChatStreamChunk,
    LedgerEvent,
    RateLimitDecision,
    SqlEstimate,
    SqlExecutionResult,
    TenantPolicy,
)


@dataclass(frozen=True, slots=True)
class StoredApiKey:
    key_id: str
    tenant_id: str
    key_prefix: str
    key_sha256: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class IdempotencyRecord:
    tenant_id: str
    idempotency_key: str
    request_sha256: str
    state: str
    response_status: int | None
    response_body: dict[str, Any] | None
    response_headers: dict[str, str] | None
    expires_at: datetime


class LLMProvider(Protocol):
    provider_name: str

    async def complete(
        self,
        request: ChatRequest,
        *,
        model: str,
        timeout_s: float,
    ) -> ChatResponse: ...

    def stream(
        self,
        request: ChatRequest,
        *,
        model: str,
        timeout_s: float,
    ) -> AsyncIterator[ChatStreamChunk]: ...


class EmbeddingProvider(Protocol):
    dimensions: int

    async def embed(self, text: str) -> list[float]: ...


class SemanticCacheStore(Protocol):
    async def get_exact(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        prompt_sha256: str,
    ) -> CacheEntry | None: ...

    async def search_similar(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        embedding: list[float],
        min_similarity: float,
        top_k: int = 3,
    ) -> list[CacheCandidate]: ...

    async def put(self, entry: CacheEntry) -> None: ...

    async def purge_tenant(self, *, tenant_id: str) -> int: ...


class BudgetRateLimiter(Protocol):
    async def check_and_reserve(
        self,
        *,
        tenant_id: str,
        reservation_id: str,
        month_key: str,
        rpm_limit: int,
        tpm_limit: int,
        estimated_tokens: int,
        estimated_micro_usd: int,
        monthly_cap_micro_usd: int,
        lease_ttl_s: int,
    ) -> tuple[RateLimitDecision, BudgetReservation | None]: ...

    async def reconcile(
        self,
        *,
        tenant_id: str,
        reservation_id: str,
        month_key: str,
        reserved_micro_usd: int,
        actual_micro_usd: int,
    ) -> int: ...


class WarehouseClient(Protocol):
    dialect: str

    async def estimate_query(self, *, sql: str, dialect: str) -> SqlEstimate: ...

    async def execute_readonly(
        self,
        *,
        sql: str,
        dialect: str,
        max_rows: int = 1000,
    ) -> SqlExecutionResult: ...

    async def write_ledger_batch(self, events: list[LedgerEvent]) -> int: ...


class EventLedgerPublisher(Protocol):
    async def publish(self, event: LedgerEvent) -> None: ...


class SecretVault(Protocol):
    def get_secret(self, name: str) -> str: ...


class TenantKeyStore(Protocol):
    async def get_tenant(self, tenant_id: str) -> TenantPolicy | None: ...

    async def upsert_tenant(self, policy: TenantPolicy) -> TenantPolicy: ...

    async def get_active_key_by_hash(self, key_sha256: str) -> StoredApiKey | None: ...

    async def create_api_key(self, record: StoredApiKey) -> StoredApiKey: ...

    async def revoke_api_key(self, *, tenant_id: str, key_id: str) -> bool: ...


class IdempotencyStore(Protocol):
    async def claim(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        request_sha256: str,
        expires_at: datetime,
    ) -> IdempotencyRecord | None:
        """Atomically claim key; returns None on fresh claim or existing record on conflict."""
        ...

    async def complete(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        response_status: int,
        response_body: dict[str, Any],
        response_headers: dict[str, str],
    ) -> None: ...
