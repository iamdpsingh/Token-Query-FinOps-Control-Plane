"""Dependency injection container wiring local or GCP adapters via CLOUD_PROVIDER."""

from __future__ import annotations

from dataclasses import dataclass

from finops.adapters.gcp.bigquery_warehouse import BigQueryWarehouseClient
from finops.adapters.gcp.pubsub_ledger import PubSubLedgerPublisher
from finops.adapters.gcp.secret_manager import GcpSecretManagerVault
from finops.adapters.gcp.vertex_llm import VertexAIGeminiProvider
from finops.adapters.local.duckdb_warehouse import DuckDBWarehouseClient
from finops.adapters.local.env_secret_vault import EnvSecretVault
from finops.adapters.local.fastembed_provider import DeterministicHashEmbeddingProvider
from finops.adapters.local.mock_llm import MockLLMProvider, OllamaLLMProvider
from finops.adapters.local.pgvector_cache import InMemorySemanticCacheStore
from finops.adapters.local.postgres_store import (
    InMemoryIdempotencyStore,
    InMemoryTenantKeyStore,
)
from finops.adapters.local.redis_budget import InMemoryAtomicBudgetLimiter
from finops.adapters.local.redis_stream import InMemoryEventLedgerQueue
from finops.api.settings import Settings
from finops.domain.pricing import ModelPricingCatalog, default_pricing_catalog
from finops.domain.router import ComplexityRouter
from finops.domain.sql_guard import SqlTableCatalog, default_sql_catalog
from finops.ports.interfaces import (
    BudgetRateLimiter,
    EmbeddingProvider,
    EventLedgerPublisher,
    IdempotencyStore,
    LLMProvider,
    SecretVault,
    SemanticCacheStore,
    TenantKeyStore,
    WarehouseClient,
)
from finops.services.auth_service import AuthService
from finops.services.budget_service import BudgetGuardService
from finops.services.gateway_service import GatewayService
from finops.services.idempotency_service import IdempotencyService
from finops.services.ledger_worker import LedgerWorker, ResilientLedgerPublisher
from finops.services.semantic_cache_service import SemanticCacheService
from finops.services.sql_guard_service import SqlGuardService
from finops.telemetry.metrics import FinOpsMetrics


@dataclass(slots=True)
class AppContainer:
    settings: Settings
    metrics: FinOpsMetrics
    secret_vault: SecretVault
    tenant_store: TenantKeyStore
    idempotency_store: IdempotencyStore
    budget_limiter: BudgetRateLimiter
    cache_store: SemanticCacheStore
    embedder: EmbeddingProvider
    llm_provider: LLMProvider
    warehouse: WarehouseClient
    ledger_queue: InMemoryEventLedgerQueue
    ledger_publisher: EventLedgerPublisher
    ledger_worker: LedgerWorker
    auth_service: AuthService
    idempotency_service: IdempotencyService
    budget_service: BudgetGuardService
    cache_service: SemanticCacheService
    gateway_service: GatewayService
    sql_guard_service: SqlGuardService
    duckdb_warehouse: DuckDBWarehouseClient | None = None


def build_container(
    settings: Settings | None = None,
    *,
    llm_provider: LLMProvider | None = None,
    duckdb_path: str | None = None,
) -> AppContainer:
    """Build a complete Hexagonal DI container for either local or GCP cloud provider."""
    cfg = settings if settings is not None else Settings()
    metrics = FinOpsMetrics()
    pricing: ModelPricingCatalog = default_pricing_catalog()
    sql_catalog: SqlTableCatalog = default_sql_catalog()

    tenant_store: TenantKeyStore = InMemoryTenantKeyStore()
    idempotency_store: IdempotencyStore = InMemoryIdempotencyStore()
    budget_limiter: BudgetRateLimiter = InMemoryAtomicBudgetLimiter()
    cache_store: SemanticCacheStore = InMemorySemanticCacheStore()
    embedder: EmbeddingProvider = DeterministicHashEmbeddingProvider()
    ledger_queue = InMemoryEventLedgerQueue()
    duckdb_client: DuckDBWarehouseClient | None = None

    if cfg.cloud_provider == "gcp":
        secret_vault: SecretVault = GcpSecretManagerVault(project_id=cfg.gcp_project_id)
        chosen_llm: LLMProvider = (
            llm_provider
            if llm_provider is not None
            else VertexAIGeminiProvider(
                project_id=cfg.gcp_project_id,
                location=cfg.gcp_region,
            )
        )
        warehouse: WarehouseClient = BigQueryWarehouseClient(
            project_id=cfg.gcp_project_id,
            dataset_id=cfg.gcp_bigquery_dataset,
        )
        primary_publisher: EventLedgerPublisher = PubSubLedgerPublisher(
            project_id=cfg.gcp_project_id,
            topic_id=cfg.gcp_pubsub_topic,
        )
    else:
        secret_vault = EnvSecretVault()
        if llm_provider is not None:
            chosen_llm = llm_provider
        elif cfg.llm_backend == "ollama":
            chosen_llm = OllamaLLMProvider(
                base_url=cfg.ollama_base_url,
                allowed_hosts=cfg.parsed_allowed_upstream_hosts(),
            )
        else:
            chosen_llm = MockLLMProvider()

        resolved_db = duckdb_path if duckdb_path is not None else cfg.duckdb_path
        duckdb_client = DuckDBWarehouseClient(db_path=resolved_db, catalog=sql_catalog)
        warehouse = duckdb_client
        primary_publisher = ledger_queue

    resilient_publisher = ResilientLedgerPublisher(primary=primary_publisher, metrics=metrics)
    ledger_worker = LedgerWorker(
        source=ledger_queue,
        warehouse=warehouse,
        metrics=metrics,
        batch_size=200,
        flush_interval_s=0.5,
    )

    auth_service = AuthService(store=tenant_store)
    idempotency_service = IdempotencyService(store=idempotency_store)
    budget_service = BudgetGuardService(limiter=budget_limiter)
    cache_service = SemanticCacheService(
        store=cache_store,
        embedder=embedder,
        default_ttl_s=cfg.default_cache_ttl_seconds,
    )
    router = ComplexityRouter()
    gateway_service = GatewayService(
        budget_service=budget_service,
        cache_service=cache_service,
        router=router,
        primary_provider=chosen_llm,
        pricing=pricing,
        ledger_publisher=resilient_publisher,
        metrics=metrics,
    )
    sql_guard_service = SqlGuardService(
        warehouse=warehouse,
        ledger_publisher=resilient_publisher,
        metrics=metrics,
        catalog=sql_catalog,
    )

    return AppContainer(
        settings=cfg,
        metrics=metrics,
        secret_vault=secret_vault,
        tenant_store=tenant_store,
        idempotency_store=idempotency_store,
        budget_limiter=budget_limiter,
        cache_store=cache_store,
        embedder=embedder,
        llm_provider=chosen_llm,
        warehouse=warehouse,
        ledger_queue=ledger_queue,
        ledger_publisher=resilient_publisher,
        ledger_worker=ledger_worker,
        auth_service=auth_service,
        idempotency_service=idempotency_service,
        budget_service=budget_service,
        cache_service=cache_service,
        gateway_service=gateway_service,
        sql_guard_service=sql_guard_service,
        duckdb_warehouse=duckdb_client,
    )
