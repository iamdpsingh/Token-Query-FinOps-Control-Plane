"""Pydantic v2 HTTP boundary schemas (exact decimal USD strings, no float money)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from finops.domain.models import DegradedBudgetMode


class ChatMessageSchema(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1, max_length=120_000)


class ChatCompletionRequestSchema(BaseModel):
    model: str = Field(default="auto", min_length=1, max_length=128)
    messages: list[ChatMessageSchema] = Field(min_length=1, max_length=128)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=1, le=32_768)
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    response_format: dict[str, Any] | None = None


class SqlAnalyzeRequestSchema(BaseModel):
    sql: str = Field(min_length=1, max_length=100_000)
    dialect: Literal["bigquery", "duckdb", "postgres", "snowflake"] = "bigquery"
    feature_tag: str = Field(default="default", min_length=1, max_length=64)


class SqlExecuteRequestSchema(BaseModel):
    sql: str = Field(min_length=1, max_length=100_000)
    dialect: Literal["bigquery", "duckdb", "postgres", "snowflake"] = "duckdb"
    max_rows: int = Field(default=100, ge=1, le=5000)
    feature_tag: str = Field(default="default", min_length=1, max_length=64)


class TenantUpsertRequestSchema(BaseModel):
    tenant_id: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_\-]+$")
    display_name: str = Field(min_length=1, max_length=128)
    monthly_cap_usd: Decimal = Field(ge=Decimal("0"))
    rpm_limit: int = Field(default=120, ge=1, le=100_000)
    tpm_limit: int = Field(default=250_000, ge=100, le=100_000_000)
    max_sql_query_usd: Decimal = Field(default=Decimal("0.50"), ge=Decimal("0"))
    cache_similarity_tau: float = Field(default=0.93, ge=0.70, le=0.999)
    degraded_budget_mode: DegradedBudgetMode = DegradedBudgetMode.FAIL_CLOSED


class CachePurgeRequestSchema(BaseModel):
    tenant_id: str = Field(min_length=2, max_length=64)
