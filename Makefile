.PHONY: help sync up down run demo check-fast test test-integration dbt-test tf-validate eval benchmark check-full

COMPOSE_FILE := infra/docker/docker-compose.yml

help: ## Show available Aegis FinOps commands
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

sync: ## Install Python runtime and dev dependencies with uv
	uv sync --extra dev

up: ## Start local $0 Docker stack (Postgres+pgvector, Redis, OTel, Prometheus, Grafana)
	docker compose -f $(COMPOSE_FILE) up -d

down: ## Stop and remove local Docker containers and volumes
	docker compose -f $(COMPOSE_FILE) down -v

run: ## Run FastAPI control plane locally with reload (CLOUD_PROVIDER=local)
	CLOUD_PROVIDER=local uv run uvicorn finops.api.app:create_app --factory --reload --host 0.0.0.0 --port 8000

check-fast: ## (<5s) Run ruff lint/format, mypy --strict, Hexagonal import-linter, and gitleaks (if installed)
	uv run ruff check src tests
	uv run ruff format --check src tests
	uv run mypy --strict src tests
	uv run lint-imports
	@if command -v gitleaks >/dev/null 2>&1; then \
		gitleaks dir . --redact --no-banner; \
	else \
		echo "WARN: gitleaks not installed locally; enforced in CI."; \
	fi

test: ## (<90s) Run unit and contract tests with >=85% coverage gate
	uv run pytest tests/unit tests/contract --cov=src/finops --cov-report=term-missing --cov-fail-under=85

test-integration: ## Run integration tests against Dockerized Redis, Postgres(pgvector), and DuckDB
	uv run pytest tests/integration -m integration

dbt-test: ## Build and test dbt Core FinOps marts against local DuckDB target
	dbt build --project-dir warehouse/dbt --profiles-dir warehouse/dbt --target local

tf-validate: ## Validate GCP Terraform modules formatting and syntax ($0 live spend)
	terraform fmt -check -recursive infra/terraform
	terraform -chdir=infra/terraform/gcp init -backend=false
	terraform -chdir=infra/terraform/gcp validate

eval: ## Run 500-prompt semantic cache drift eval and 100-query SQL guard eval gates
	uv run python evals/run_cache_eval.py --gate
	uv run python evals/run_sql_eval.py --gate

benchmark: ## Run 5,000-request replay benchmark and regenerate benchmarks/RESULTS.md
	uv run python benchmarks/run_benchmark.py --requests 5000 --output benchmarks/RESULTS.md

demo: ## Run 60-second reproducible local E2E demo
	uv run python scripts/demo.py

check-full: check-fast test dbt-test tf-validate eval ## Run complete CI verification suite
