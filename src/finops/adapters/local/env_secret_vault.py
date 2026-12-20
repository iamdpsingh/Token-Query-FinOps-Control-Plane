"""Local environment-variable SecretVault adapter."""

from __future__ import annotations

import os
from collections.abc import Mapping

from finops.domain.errors import NotFoundError


class EnvSecretVault:
    """Reads secrets from environment variables (or an injected mapping for tests)."""

    def __init__(self, *, environ: Mapping[str, str] | None = None) -> None:
        self._environ = environ if environ is not None else os.environ

    def get_secret(self, name: str) -> str:
        key = name.strip()
        if not key:
            raise ValueError("Secret name must not be empty")
        value = self._environ.get(key)
        if value is None or value == "":
            raise NotFoundError(
                f"Secret '{key}' not found in environment",
                details={"secret_name": key},
            )
        return value
