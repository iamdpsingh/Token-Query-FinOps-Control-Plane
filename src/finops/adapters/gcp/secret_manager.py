"""GCP Secret Manager adapter conforming to the SecretVault protocol."""

from __future__ import annotations

import importlib
from typing import Protocol

from finops.domain.errors import ControlPlaneUnavailableError, NotFoundError


class _SecretPayload(Protocol):
    @property
    def data(self) -> bytes: ...


class _SecretVersionResponse(Protocol):
    @property
    def payload(self) -> _SecretPayload: ...


class _SecretManagerClient(Protocol):
    def access_secret_version(self, *, request: dict[str, str]) -> _SecretVersionResponse: ...


class GcpSecretManagerVault:
    """Fetches secret payloads from Google Cloud Secret Manager with lazy SDK loading."""

    def __init__(
        self,
        *,
        project_id: str,
        client: _SecretManagerClient | None = None,
    ) -> None:
        if not project_id.strip():
            raise ValueError("project_id is required for GcpSecretManagerVault")
        self._project_id = project_id
        self._client = client

    def _get_client(self) -> _SecretManagerClient:
        if self._client is not None:
            return self._client
        try:
            sm = importlib.import_module("google.cloud.secretmanager")
        except ImportError as exc:
            raise ControlPlaneUnavailableError(
                "google-cloud-secret-manager is required for GcpSecretManagerVault"
            ) from exc
        client: _SecretManagerClient = sm.SecretManagerServiceClient()
        self._client = client
        return client

    def get_secret(self, name: str) -> str:
        secret_name = name.strip()
        if not secret_name:
            raise ValueError("Secret name must not be empty")
        resource = f"projects/{self._project_id}/secrets/{secret_name}/versions/latest"
        try:
            response = self._get_client().access_secret_version(request={"name": resource})
        except Exception as exc:
            raise NotFoundError(
                f"Secret '{secret_name}' could not be retrieved from Secret Manager",
                details={"secret_name": secret_name, "reason": type(exc).__name__},
            ) from exc
        return response.payload.data.decode("utf-8")
