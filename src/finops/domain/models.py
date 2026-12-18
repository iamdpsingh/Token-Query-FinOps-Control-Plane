"""Pure domain entities, enums, and exact integer micro-USD currency utilities."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Any

MICRO_USD_PER_USD = 1_000_000
_MICRO_SCALE = Decimal(MICRO_USD_PER_USD)
_SIX_PLACES = Decimal("0.000001")


def usd_to_micro_usd(amount: Decimal | int | str) -> int:
    """Convert an exact USD amount to non-negative integer micro-USD (never float)."""
    dec = Decimal(amount) if isinstance(amount, (int, str)) else amount
    if dec < 0:
        raise ValueError("USD amount must be non-negative")
    scaled = (dec * _MICRO_SCALE).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(scaled)


def micro_usd_to_decimal(micro_usd: int) -> Decimal:
    """Convert integer micro-USD to an exact 6-decimal-place Decimal USD value."""
    return (Decimal(micro_usd) / _MICRO_SCALE).quantize(_SIX_PLACES)


def micro_usd_to_usd_str(micro_usd: int) -> str:
    """Format integer micro-USD as a fixed 6-decimal USD string (e.g., '0.000412')."""
    return f"{micro_usd_to_decimal(micro_usd):.6f}"


class DegradedBudgetMode(StrEnum):
    FAIL_CLOSED = "fail_closed"
    LOCAL_FALLBACK = "local_fallback"


class CacheControlMode(StrEnum):
    DEFAULT = "default"
    NO_CACHE = "no-cache"
    NO_STORE = "no-store"


class RoutingMode(StrEnum):
    AUTO = "auto"
    FAST = "fast"
    FRONTIER = "frontier"


class RouteTier(StrEnum):
    FAST = "fast"
    FRONTIER = "frontier"
    CACHED = "cached"


class CacheStatus(StrEnum):
    HIT_L1 = "HIT_L1"
    HIT_SEMANTIC = "HIT_SEMANTIC"
    MISS = "MISS"
    BYPASS_POLICY = "BYPASS_POLICY"
    BYPASS_DEGRADED = "BYPASS_DEGRADED"
    BYPASS_LOADSHED = "BYPASS_LOADSHED"


class SqlVerdict(StrEnum):
    ALLOWED = "ALLOWED"
    WARN = "WARN"
    BLOCKED = "BLOCKED"


class SqlViolationSeverity(StrEnum):
    WARN = "WARN"
    BLOCK = "BLOCK"


class LedgerEventType(StrEnum):
    LLM_REQUEST = "llm_request"
    SQL_QUERY = "sql_query"


@dataclass(frozen=True, slots=True)
class TenantPolicy:
    tenant_id: str
    display_name: str
    monthly_cap_micro_usd: int
    rpm_limit: int
    tpm_limit: int
    max_sql_query_micro_usd: int
    cache_similarity_tau: float = 0.93
    degraded_budget_mode: DegradedBudgetMode = DegradedBudgetMode.FAIL_CLOSED

    def __post_init__(self) -> None:
        if self.monthly_cap_micro_usd < 0:
            raise ValueError("monthly_cap_micro_usd must be non-negative")
        if self.rpm_limit <= 0 or self.tpm_limit <= 0:
            raise ValueError("rpm_limit and tpm_limit must be positive")
        if self.max_sql_query_micro_usd < 0:
            raise ValueError("max_sql_query_micro_usd must be non-negative")
        if not (0.70 <= self.cache_similarity_tau <= 0.999):
            raise ValueError("cache_similarity_tau must be between 0.70 and 0.999")


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class ChatRequest:
    tenant_id: str
    model: str
    messages: tuple[ChatMessage, ...]
    temperature: float = 0.0
    max_tokens: int = 512
    stream: bool = False
    has_tools: bool = False
    tools_hash: str = "none"
    response_format_hash: str = "none"
    feature_tag: str = "default"
    cache_control: CacheControlMode = CacheControlMode.DEFAULT
    routing_mode: RoutingMode = RoutingMode.AUTO

    def __post_init__(self) -> None:
        if not self.messages:
            raise ValueError("messages must not be empty")
        if self.max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        if not (0.0 <= self.temperature <= 2.0):
            raise ValueError("temperature must be between 0.0 and 2.0")


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0

    def __post_init__(self) -> None:
        if (
            self.input_tokens < 0
            or self.output_tokens < 0
            or self.cached_input_tokens < 0
            or self.reasoning_tokens < 0
        ):
            raise ValueError("token counts must be non-negative")
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("cached_input_tokens cannot exceed input_tokens")

    @property
    def uncached_input_tokens(self) -> int:
        return self.input_tokens - self.cached_input_tokens

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.reasoning_tokens


@dataclass(frozen=True, slots=True)
class ChatResponse:
    response_id: str
    provider: str
    model: str
    content: str
    finish_reason: str
    usage: TokenUsage
    upstream_latency_ms: float


@dataclass(frozen=True, slots=True)
class ChatStreamChunk:
    response_id: str
    model: str
    delta_content: str
    finish_reason: str | None = None
    usage: TokenUsage | None = None


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    rpm_remaining: int
    tpm_remaining: int
    retry_after_s: int = 0


@dataclass(frozen=True, slots=True)
class BudgetReservation:
    reservation_id: str
    tenant_id: str
    reserved_micro_usd: int
    remaining_micro_usd: int


@dataclass(frozen=True, slots=True)
class CacheEntry:
    entry_id: str
    tenant_id: str
    cache_scope_key: str
    prompt_sha256: str
    slot_signature: dict[str, tuple[str, ...]]
    embedding: tuple[float, ...]
    response_content: str
    routed_model: str
    baseline_micro_usd: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class CacheCandidate:
    entry: CacheEntry
    similarity: float


@dataclass(frozen=True, slots=True)
class SqlViolation:
    rule_id: str
    severity: SqlViolationSeverity
    table: str | None
    column: str | None
    message: str


@dataclass(frozen=True, slots=True)
class SqlEstimate:
    estimated_bytes: int
    billable_bytes: int
    estimated_micro_usd: int
    referenced_tables: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SqlExecutionResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    row_count: int
    actual_bytes: int
    actual_micro_usd: int


@dataclass(frozen=True, slots=True)
class SqlAnalysisResult:
    request_id: str
    verdict: SqlVerdict
    dialect: str
    estimated_bytes: int
    billable_bytes: int
    estimated_micro_usd: int
    max_allowed_micro_usd: int
    violations: tuple[SqlViolation, ...] = ()
    suggested_rewrite: str | None = None
    estimated_rewrite_savings_pct: float = 0.0


@dataclass(frozen=True, slots=True)
class LedgerEvent:
    event_id: str
    event_type: LedgerEventType
    event_ts: datetime
    request_id: str
    tenant_id: str
    feature_tag: str
    payload: dict[str, Any] = field(default_factory=dict)
