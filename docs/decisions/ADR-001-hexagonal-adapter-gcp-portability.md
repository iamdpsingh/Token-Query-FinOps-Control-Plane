# ADR-001: Hexagonal Ports & Adapters for \$0 Local-First and <30-Minute GCP Portability

## Status
Accepted

## Date
2026-12-18

## Context
Aegis FinOps Control Plane must satisfy two seemingly opposing commercial and hiring requirements:
1. Any B2B buyer, CTO, or engineering interviewer must be able to run the full end-to-end stack (`make demo`), execute integration tests, and reproduce the 5,000-request benchmark **100% locally at \$0 cloud spend** via Docker Compose — with zero GCP account or credit card required.
2. Production customers on Google Cloud Platform must be able to deploy the exact same control plane onto Cloud Run, Cloud Memorystore, Cloud SQL (`pgvector`), BigQuery (`dry_run`), Vertex AI, Cloud Pub/Sub, and Secret Manager in **under 30 minutes** without rewriting business logic.

Directly calling `google.cloud.bigquery` or `vertexai` inside FastAPI routes or service modules couples domain logic to GCP credentials, breaks zero-cost local execution, and forces brittle mocking in tests.

## Decision
Structure the Python codebase strictly using **Hexagonal Architecture (Ports & Adapters)**:
- `src/finops/domain/`: Pure Python domain entities, micro-USD math, pricing catalog, complexity scorer, entity/slot guard, and `sqlglot` AST sargability analyzer — **zero I/O or cloud SDK imports**.
- `src/finops/ports/`: Minimal `typing.Protocol` interfaces (`LLMProvider`, `EmbeddingProvider`, `SemanticCacheStore`, `BudgetRateLimiter`, `WarehouseClient`, `EventLedgerPublisher`, `SecretVault`).
- `src/finops/adapters/local/` & `src/finops/adapters/gcp/`: Drop-in concrete implementations selected at startup exclusively inside `src/finops/api/container.py` via `CLOUD_PROVIDER=local|gcp`.
- Enforce boundary rules mechanically in CI via `import-linter` (`CONSTRAINTS.md`) and pair GCP adapters with validated Terraform modules in `infra/terraform/gcp/`.

## Alternatives Considered

### Option A: Hard-code GCP SDKs and use local emulators (e.g., `bigquery-emulator`)
- **Pros:** Fewer adapter classes.
- **Cons:** Unofficial BigQuery/Vertex emulators do not accurately replicate `dry_run=True` byte estimation or Vertex AI streaming, break frequently, and still leak cloud SDK dependencies into core logic.
- **Rejected:** Violates zero-error reliability and locks tests to flaky third-party emulators.

### Option B: Fork LiteLLM Proxy and bolt on a SQL script
- **Pros:** Instant access to 100+ LLM provider integrations.
- **Cons:** Inherits massive upstream complexity and codebase coupling; difficult to guarantee strict <35ms p95 overhead, atomic Reserve-Execute-Reconcile micro-USD budgets, tenant-scoped entity-guarded semantic caching, and clean Hexagonal boundaries.
- **Rejected:** We are building a tight, auditable, unified Token + SQL FinOps control plane, not maintaining a general-purpose multi-hundred-provider wrapper.

## Consequences
- **Positive:** `make demo`, integration tests, and benchmarks run deterministically offline at \$0 cost; swapping to GCP is a single environment variable plus `terraform apply`.
- **Positive:** Domain unit tests execute in milliseconds with zero Docker/cloud dependencies.
- **Trade-off:** Requires maintaining contract conformance tests ensuring `adapters/local/` and `adapters/gcp/` preserve identical semantics (mitigated by shared contract test suites in `tests/contract/`).
