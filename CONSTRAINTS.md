# CONSTRAINTS.md — Mechanically Enforced Quality Contract

Last reviewed: 2026-12-20 by Principal Architect (V1 Release Gate — Measured Baselines Locked)

> **Rule:** Every agent and contributor MUST read this file before writing code. **This file does not get weakened to make a change pass.** Tightening a threshold is encouraged; loosening one requires an explicit PR review and a dated row in the **Exceptions** table below.

---

## 1. Floor (Always Enforced — Zero Exceptions, Blocks Every Task)

- **No new suppression comments:** `# noqa`, `# type: ignore`, `# pragma: no cover` (except `if TYPE_CHECKING:` blocks), `nosemgrep`, `gitleaks:allow`.
- **No unimplemented stubs:** `raise NotImplementedError`, `pass` in non-Protocol methods, empty `except: pass`, or `TODO` placeholders in shipped paths.
- **No weakened tests:** No `@pytest.mark.skip`, `@pytest.mark.xfail`, deleted test files, or stripped assertions without an explicit rationale in the commit message and human approval.
- **No secrets in source:** Zero hardcoded API keys, service-account JSONs, tokens, or `.env` files committed. Always run `gitleaks` with `--redact`.
- **No float currency math:** All cost/budget arithmetic uses `Decimal` or integer micro-USD (`int`).
- **No cross-tenant cache access:** Every cache read/write query MUST bind `tenant_id` as a mandatory filter predicate.
- **Hexagonal boundary integrity:** `src/finops/domain/` has zero I/O or cloud SDK imports; `src/finops/services/` has zero concrete adapter imports.

---

## 2. Enforced with Numbers

Every row below names the exact command that produces the verdict, the pass/fail gate, its rationale, and when it executes.

| Dimension | Rule / Threshold | Rationale | Checked By | Runs At |
|---|---|---|---|---|
| **Static Types** | Zero type errors (`strict = true`) | Catches contract mismatches across Hexagonal ports before runtime | `uv run mypy --strict src tests` | BUILD (`check-fast`, <5s) |
| **Lint & Format** | Zero lint or format errors | Enforces uniform Python 3.12 style and catches unused/buggy constructs | `uv run ruff check src tests evals benchmarks && uv run ruff format --check src tests` | BUILD (`check-fast`, <5s) |
| **Secret Scanning (External)** | Zero findings (redacted output) | Prevents API keys or GCP creds entering git history or agent transcripts | `gitleaks dir . --redact --no-banner` | BUILD (`check-fast`, <5s) & CI |
| **Architecture Boundaries** | Zero forbidden cross-layer imports | Guarantees <30-min GCP swap by preventing SDK leaks into domain/services | `uv run lint-imports` (import-linter contract) | BUILD (`check-fast`, <5s) & CI |
| **Unit & Contract Tests** | 100% pass; **≥85% line coverage on changed files** | High enough to require branch testing on billing/cache/SQL paths without blocking config files | `uv run pytest tests/unit tests/contract --cov=src/finops --cov-report=lcov --cov-fail-under=85` | VERIFY (`make test`, <90s) & CI |
| **Integration Tests** | 100% pass against real Redis + pgvector + DuckDB | Proves Lua atomicity, HNSW filtering, and DuckDB batch writes without mocks | `uv run pytest tests/integration` | REVIEW & CI |
| **Static Security (External)** | Zero `HIGH` / `CRITICAL` / `ERROR` findings | Blocks SQLi, SSRF, unsafe deserialization, and weak crypto | `semgrep scan --config p/python --config p/security-audit --error src/` | REVIEW & CI |
| **Dependency Vulns (External)** | Zero `HIGH` or `CRITICAL` CVEs | Prevents shipping vulnerable third-party packages to B2B buyers | `osv-scanner scan source -r .` | CI (`check-full`) |
| **dbt Data Quality** | 100% schema, not-null, unique, and reconciliation tests pass | Ensures FinOps ledger marts match raw gateway spend within ±\$0.0001 | `dbt build --project-dir warehouse/dbt --profiles-dir warehouse/dbt` | REVIEW & CI |
| **Terraform IaC (External)** | Zero formatting, syntax, or lint errors | Guarantees <30-min GCP portability continuously at \$0 live cloud cost | `terraform fmt -check -recursive infra/terraform && terraform -chdir=infra/terraform/gcp validate && tflint --chdir=infra/terraform/gcp` | REVIEW & CI |
| **Golden Eval: Cache Isolation** | **0.0% cross-tenant cache leaks** (0 allowed) | A single cross-tenant hit is a Sev-1 security breach | `uv run python evals/run_cache_eval.py --gate` | REVIEW & CI |
| **Golden Eval: Semantic Drift** | **≤1.5% false-positive rate** at selected threshold (`0.93` default) while achieving **≥30% hit rate** on paraphrase set | Proves mathematically that entity/temporal/numeric guards stop wrong answers without killing savings | `uv run python evals/run_cache_eval.py --gate` | REVIEW & CI |
| **Golden Eval: SQL Cost Guard** | **100% catch rate** on forbidden/unbounded queries; **≤2% false positive** on valid pruned queries | Finance/Data teams reject noisy or leaky SQL blockers | `uv run python evals/run_sql_eval.py --gate` | REVIEW & CI |
| **Gateway Latency Budget** | **p95 control-plane overhead ≤35ms** (cache hit & miss proxy path excluding upstream LLM) | Keeps FinOps proxy invisible to end-user latency SLOs | `uv run python benchmarks/run_benchmark.py --ci-smoke --max-p95-ms 35` | CI (`check-full`) |
| **UI Accessibility (External)** | Zero `critical` or `serious` axe WCAG 2.2 AA violations (when Admin UI is served) | Enterprise B2B procurement requirement | `npx @axe-core/cli "$PREVIEW_URL" --tags wcag2a,wcag2aa,wcag21aa --exit` | Preview / UI PRs |

> **External Opinion Check:** This contract enforces at least 5 independent external checkers (`gitleaks`, `semgrep`, `osv-scanner`, `terraform validate`/`tflint`, `axe-core`) in addition to our own unit/eval suites so the quality bar is never circular.

---

## 3. Lifecycle Placement & Latency Budgets

| Phase | Command | What Runs | Wall-Clock Budget |
|---|---|---|---|
| **BUILD** (every edit) | `make check-fast` | `ruff`, `mypy --strict`, `gitleaks --redact`, `lint-imports` | **≤ 5 seconds** |
| **VERIFY** (task end) | `make test` | Unit + contract pytest + changed-file coverage (≥85%) | **≤ 90 seconds** |
| **REVIEW** (pre-PR) | `make check-review` | Integration tests + dbt build + Terraform validate + Golden Evals + Semgrep | **≤ 4 minutes** |
| **SHIP** (GitHub Actions CI) | `make check-full` | Everything above + `osv-scanner` + benchmark latency gate + floor-guard diff check | **≤ 8 minutes** |

---

## 4. Measured, Not Yet Enforced (Ratchets)

Measured V1 baselines recorded on 2026-12-20 from `make test` and `make benchmark` ([benchmarks/RESULTS.md](./benchmarks/RESULTS.md)); every subsequent PR must not regress beyond a `0.5%` ratchet tolerance.

| Metric | V1 Measured Baseline (2026-12-20) | Direction | Checked By |
|---|---|---|---|
| Overall repository line coverage | **`86.61%`** (76 unit + contract tests passing) | Must not fall | `make test` (`pytest --cov`) |
| Gateway p95 cache-hit overhead (ms) | **`0.06 ms` (`HIT_L1`) / `11.93 ms` (`HIT_SEMANTIC`)** (target ≤ 25ms) | Must not grow > 10% | `benchmarks/run_benchmark.py` |
| Gateway p95 cache-miss overhead (ms) | **`12.07 ms` (`MISS`) / `11.14 ms` overall** (target ≤ 35ms) | Must not grow > 10% | `benchmarks/run_benchmark.py` |
| Docker image size (control-plane) | `Pending first docker build in CI` (target ≤ 450 MB; multi-stage `Dockerfile` added) | Must not grow > 15% | `docker images` in CI |
| Simulated monthly cost savings (%) | **`99.60%`** (`$253.517262` saved across 5,000 LLM + SQL requests; target ≥ 35%) | Must not fall > 2% | `benchmarks/run_benchmark.py` |

---

## 5. Bar-Guarding Checklist (Reviewed on Every PR)

Before approving any PR or autonomous agent output, verify against `git diff main...HEAD`:
1. **No silent threshold weakening:** Did `CONSTRAINTS.md` or eval gate arguments lower a threshold?
2. **No easier tests:** Were assertions deleted, tolerances widened, or `@pytest.mark.skip` added?
3. **No silenced checkers:** Were `# noqa`, `# type: ignore`, `nosemgrep`, or `gitleaks:allow` added?
4. **No half-finished stubs:** Any `NotImplementedError`, bare `pass`, or `TODO` in `src/`?
5. **No unapproved exceptions:** Any new row in Section 6 without an owner and expiry ≤90 days?

---

## 6. Exceptions

| ID | Rule | Path | Reason | Owner | Expires (Max 90d) |
|---|---|---|---|---|---|
| **EX-001** | OSV-Scanner (`GHSA-rr9w-vmjp-9cg9`, Medium CVSS 5.7) | `osv-scanner.toml` (`uv.lock` → `pillow 13.0.0`) | No upstream Pillow fix yet (`FIXED VERSION: --`); Pillow `ImageMath` TIFF processing is never invoked (transitive dep of optional `fastembed` text embeddings only) | `@iamdpsingh` | `2027-02-20` |
