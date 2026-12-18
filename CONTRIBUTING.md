# Contributing to Aegis — Token & Query FinOps Control Plane

**Maintainer & Copyright Holder:** Dhruv Pratap Singh ([@iamdpsingh](https://github.com/iamdpsingh))

Thank you for contributing! This repository follows strict, commercial-grade engineering standards so every change remains auditable, secure, cloud-portable, and fast.

---

## 1. Before You Write Any Code

Read these three short files first:
1. [AGENTS.md](./AGENTS.md) — Architecture layout, Hexagonal boundary rules, micro-USD math rules, and commands.
2. [CONSTRAINTS.md](./CONSTRAINTS.md) — Mechanically enforced quality bar (**do not weaken thresholds or silence checks**).
3. [SPEC.md](./SPEC.md) & [DECISIONS.md](./DECISIONS.md) — V1 scope boundaries and locked architectural decisions.

---

## 2. Local \$0 Development Setup

All development, testing, and benchmarking run 100% locally at \$0 cloud cost:

```bash
# 1. Clone and enter the repository
git clone https://github.com/iamdpsingh/Token-Query-FinOps-Control-Plane.git
cd Token-Query-FinOps-Control-Plane

# 2. Start local Postgres (pgvector), Redis, OTel Collector, Prometheus & Grafana
make up

# 3. Run the fast quality gate (<5s)
make check-fast

# 4. Run unit, contract, and integration suites
make test
make test-integration
```

---

## 3. Branching, Atomic Commits & Pull Request Process

We follow **Trunk-Based Development**:
- **Never commit directly to `main`.** Branch from `main` using descriptive prefixes:
  - `feat/<short-name>` — New capability or vertical slice
  - `fix/<short-name>` — Bug fix (must include a failing reproduction test first)
  - `docs/<short-name>` — Documentation, specs, or ADRs
  - `chore/<short-name>` — Tooling, CI, dependencies, or IaC
  - `refactor/<short-name>` — Behavior-preserving cleanup
- **Small Atomic Commits (~50–300 lines):** Each commit does one logical unit using Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`). Do not mix formatting, refactoring, and behavioral changes in one commit.
- **One Focused PR per Logical Change:** Keep PRs small, easy to review, and reversible.
- **No Unsolicited Scope Creep:** Touch only files directly required by your issue or task in [tasks/todo.md](./tasks/todo.md).

---

## 4. Non-Negotiable Quality Gates

Every PR must pass CI (`make check-full`) without exception:
- **Zero Static Errors:** `ruff check`, `ruff format --check`, `mypy --strict`, `lint-imports` (Hexagonal boundaries).
- **Zero Secrets or High/Critical Vulns:** `gitleaks --redact`, `semgrep`, `osv-scanner`.
- **Tests & Coverage:** TDD red-green workflow; `≥85%` coverage on changed lines; integration tests green against real Redis + `pgvector` + DuckDB.
- **No Floor Violations:** No `# noqa`, `# type: ignore`, `@pytest.mark.skip`, `NotImplementedError` stubs, or `float` currency arithmetic.
- **Golden Eval & IaC Gates:** `0.0%` cross-tenant cache leaks, `≤1.5%` semantic drift, `100%` SQL policy catch rate, `dbt build`, and `terraform fmt/validate` + `tflint`.

---

## 5. Pull Request Checklist

Before opening a PR, confirm:
- [ ] Linked to a task in [tasks/todo.md](./tasks/todo.md) or GitHub Issue
- [ ] `make check-fast` and `make test` pass locally
- [ ] No secrets, `.env` files, or raw prompt logs included in diffs
- [ ] Public API, schema, or ADR updates documented alongside the change
- [ ] PR description states **What changed**, **Why**, and **Verification evidence**

---

## 6. Licensing & Contributions

By submitting a Pull Request, you agree that your contributions are licensed under the repository's [LICENSE](./LICENSE) (Apache License 2.0) held by **Dhruv Pratap Singh**. For security issues, follow [SECURITY.md](./SECURITY.md) rather than opening a public issue or PR.
