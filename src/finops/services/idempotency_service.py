"""Atomic Idempotency-Key guard preventing duplicate billing across client retries."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from finops.domain.errors import IdempotencyInFlightError, IdempotencyKeyReusedError
from finops.ports.interfaces import IdempotencyStore


def hash_request_payload(payload: dict[str, Any]) -> str:
    """Compute deterministic canonical SHA-256 fingerprint of a JSON request payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class IdempotencyOutcome:
    replayed: bool
    response_status: int | None = None
    response_body: dict[str, Any] | None = None
    response_headers: dict[str, str] | None = None


class IdempotencyService:
    """Enforces atomic claim, payload-hash verification (422), and in-flight rejection (409)."""

    def __init__(self, *, store: IdempotencyStore, default_ttl_s: int = 86_400) -> None:
        self._store = store
        self._default_ttl_s = max(60, default_ttl_s)

    async def claim_or_replay(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        payload: dict[str, Any],
        ttl_seconds: int | None = None,
    ) -> IdempotencyOutcome:
        request_sha256 = hash_request_payload(payload)
        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl_s
        expires_at = datetime.now(tz=UTC) + timedelta(seconds=ttl)

        existing = await self._store.claim(
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            request_sha256=request_sha256,
            expires_at=expires_at,
        )
        if existing is None:
            return IdempotencyOutcome(replayed=False)

        if not hmac.compare_digest(existing.request_sha256, request_sha256):
            raise IdempotencyKeyReusedError(
                "Idempotency-Key was already used with a different request payload.",
                details={"idempotency_key": idempotency_key},
            )

        if existing.state == "in_progress":
            raise IdempotencyInFlightError(
                "A request with this Idempotency-Key is currently in progress.",
                details={"idempotency_key": idempotency_key},
            )

        return IdempotencyOutcome(
            replayed=True,
            response_status=existing.response_status,
            response_body=existing.response_body,
            response_headers=existing.response_headers,
        )

    async def complete(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        response_status: int,
        response_body: dict[str, Any],
        response_headers: dict[str, str],
    ) -> None:
        await self._store.complete(
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            response_status=response_status,
            response_body=response_body,
            response_headers=response_headers,
        )
