"""Boundary configuration loaded from environment variables via pydantic-settings."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed, boundary-validated control-plane settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    cloud_provider: Literal["local", "gcp"] = "local"
    environment: Literal["local", "staging", "production"] = "local"
    log_level: str = "INFO"
    log_prompt_content: bool = False

    admin_api_key: SecretStr = SecretStr("fcp_admin_local_dev_change_me")

    database_url: str = "postgresql://finops:finops_local_dev@localhost:5432/finops_control_plane"
    redis_url: str = "redis://localhost:6379/0"
    duckdb_path: str = "./data/finops_ledger.duckdb"

    llm_backend: Literal["mock", "ollama", "vertex"] = "mock"
    ollama_base_url: str = "http://localhost:11434"
    allowed_upstream_hosts: str = "localhost,127.0.0.1,host.docker.internal"

    embedding_backend: Literal["local", "vertex"] = "local"
    fastembed_model: str = "BAAI/bge-small-en-v1.5"
    fastembed_max_workers: int = Field(default=4, ge=1, le=32)
    fastembed_queue_limit: int = Field(default=64, ge=1, le=1024)
    default_cache_similarity_tau: float = Field(default=0.93, ge=0.70, le=0.999)
    default_cache_ttl_seconds: int = Field(default=86400, ge=60)

    otel_service_name: str = "aegis-finops-control-plane"
    otel_exporter_otlp_endpoint: str = "http://localhost:4318"

    gcp_project_id: str = ""
    gcp_region: str = "us-central1"
    gcp_bigquery_dataset: str = "finops_ledger"
    gcp_pubsub_topic: str = "finops-ledger-events"

    @model_validator(mode="after")
    def _validate_security_and_cloud_invariants(self) -> Settings:
        if self.environment == "production" and self.log_prompt_content:
            raise ValueError("log_prompt_content must be false in production")
        if self.cloud_provider == "gcp" and not self.gcp_project_id.strip():
            raise ValueError("gcp_project_id is required when cloud_provider is 'gcp'")
        return self

    def parsed_allowed_upstream_hosts(self) -> frozenset[str]:
        return frozenset(
            host.strip().lower() for host in self.allowed_upstream_hosts.split(",") if host.strip()
        )

    def is_upstream_host_allowed(self, host: str) -> bool:
        return host.strip().lower() in self.parsed_allowed_upstream_hosts()
