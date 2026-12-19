"""Tenant API key minting, SHA-256 verification, TTL caching, and instant revocation."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass

from finops.domain.errors import NotFoundError, UnauthorizedError
from finops.domain.models import TenantPolicy
from finops.ports.interfaces import StoredApiKey, TenantKeyStore

KEY_SCHEME_PREFIX = "fcp_live"


def hash_api_key(plaintext_key: str) -> str:
    """Compute hex SHA-256 digest of a raw tenant API key."""
    return hashlib.sha256(plaintext_key.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class MintedApiKey:
    key_id: str
    tenant_id: str
    key_prefix: str
    plaintext_key: str


@dataclass(frozen=True, slots=True)
class _CachedAuth:
    key_id: str
    key_sha256: str
    policy: TenantPolicy
    expires_at_monotonic: float


class AuthService:
    """Authenticates tenant Bearer tokens with SHA-256 constant-time checks and 60s cache."""

    def __init__(self, *, store: TenantKeyStore, cache_ttl_s: float = 60.0) -> None:
        self._store = store
        self._cache_ttl_s = max(0.0, cache_ttl_s)
        self._cache_by_hash: dict[str, _CachedAuth] = {}

    async def mint_api_key(self, tenant_id: str) -> MintedApiKey:
        tenant = await self._store.get_tenant(tenant_id)
        if tenant is None:
            raise NotFoundError(f"Tenant '{tenant_id}' not found")
        prefix = secrets.token_hex(4)
        secret_part = secrets.token_urlsafe(32)
        plaintext = f"{KEY_SCHEME_PREFIX}_{prefix}_{secret_part}"
        key_id = str(uuid.uuid4())
        record = StoredApiKey(
            key_id=key_id,
            tenant_id=tenant_id,
            key_prefix=prefix,
            key_sha256=hash_api_key(plaintext),
            is_active=True,
        )
        await self._store.create_api_key(record)
        return MintedApiKey(
            key_id=key_id,
            tenant_id=tenant_id,
            key_prefix=prefix,
            plaintext_key=plaintext,
        )

    async def authenticate(self, authorization_header: str) -> TenantPolicy:
        token = self._extract_bearer_token(authorization_header)
        digest = hash_api_key(token)
        now = time.monotonic()

        cached = self._cache_by_hash.get(digest)
        if cached is not None:
            if cached.expires_at_monotonic > now and hmac.compare_digest(cached.key_sha256, digest):
                return cached.policy
            self._cache_by_hash.pop(digest, None)

        stored = await self._store.get_active_key_by_hash(digest)
        if stored is None or not stored.is_active:
            raise UnauthorizedError("Invalid or revoked API key")
        if not hmac.compare_digest(stored.key_sha256, digest):
            raise UnauthorizedError("Invalid API key digest")

        policy = await self._store.get_tenant(stored.tenant_id)
        if policy is None:
            raise UnauthorizedError("Associated tenant does not exist")

        if self._cache_ttl_s > 0.0:
            self._cache_by_hash[digest] = _CachedAuth(
                key_id=stored.key_id,
                key_sha256=stored.key_sha256,
                policy=policy,
                expires_at_monotonic=now + self._cache_ttl_s,
            )
        return policy

    async def revoke_api_key(self, *, tenant_id: str, key_id: str) -> bool:
        revoked = await self._store.revoke_api_key(tenant_id=tenant_id, key_id=key_id)
        if revoked:
            stale_hashes = [
                key_hash
                for key_hash, entry in self._cache_by_hash.items()
                if entry.key_id == key_id
            ]
            for key_hash in stale_hashes:
                self._cache_by_hash.pop(key_hash, None)
        return revoked

    def invalidate_tenant_cache(self, tenant_id: str) -> None:
        stale_hashes = [
            key_hash
            for key_hash, entry in self._cache_by_hash.items()
            if entry.policy.tenant_id == tenant_id
        ]
        for key_hash in stale_hashes:
            self._cache_by_hash.pop(key_hash, None)

    @staticmethod
    def _extract_bearer_token(authorization_header: str) -> str:
        parts = authorization_header.strip().split(" ", maxsplit=1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise UnauthorizedError("Missing or malformed Bearer Authorization header")
        return parts[1].strip()
