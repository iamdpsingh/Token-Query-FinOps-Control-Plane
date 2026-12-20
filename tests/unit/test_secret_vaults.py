"""Unit tests for EnvSecretVault and GcpSecretManagerVault adapters."""

from __future__ import annotations

import pytest

from finops.adapters.gcp.secret_manager import GcpSecretManagerVault
from finops.adapters.local.env_secret_vault import EnvSecretVault
from finops.domain.errors import NotFoundError


class _FakePayload:
    def __init__(self, raw: bytes) -> None:
        self._data = raw

    @property
    def data(self) -> bytes:
        return self._data


class _FakeResponse:
    def __init__(self, raw: bytes) -> None:
        self._payload = _FakePayload(raw)

    @property
    def payload(self) -> _FakePayload:
        return self._payload


class _FakeSecretManagerClient:
    def __init__(self, store: dict[str, bytes]) -> None:
        self._store = store

    def access_secret_version(self, *, request: dict[str, str]) -> _FakeResponse:
        name = request["name"]
        if name not in self._store:
            raise KeyError(name)
        return _FakeResponse(self._store[name])


def test_env_secret_vault_reads_and_validates() -> None:
    vault = EnvSecretVault(environ={"ADMIN_API_KEY": "fcp_admin_test123"})
    assert vault.get_secret("ADMIN_API_KEY") == "fcp_admin_test123"

    with pytest.raises(NotFoundError):
        vault.get_secret("MISSING_KEY")
    with pytest.raises(ValueError):
        vault.get_secret("   ")


def test_gcp_secret_manager_vault_with_stub_client() -> None:
    client = _FakeSecretManagerClient(
        {
            "projects/aegis-prod/secrets/admin-api-key/versions/latest": b"fcp_admin_gcp_secret",
        }
    )
    vault = GcpSecretManagerVault(project_id="aegis-prod", client=client)
    assert vault.get_secret("admin-api-key") == "fcp_admin_gcp_secret"

    with pytest.raises(NotFoundError):
        vault.get_secret("does-not-exist")
    with pytest.raises(ValueError):
        vault.get_secret("")
    with pytest.raises(ValueError):
        GcpSecretManagerVault(project_id=" ")
