# Security Policy

**Owner / Maintainer:** Dhruv Pratap Singh ([@iamdpsingh](https://github.com/iamdpsingh))

Security and strict multi-tenant data isolation are non-negotiable foundations of **Aegis — Token & Query FinOps Control Plane**. Because this control plane sits directly in front of enterprise LLM traffic, customer prompts, API credentials, and analytical warehouse SQL queries, we treat any security or isolation flaw as a top-priority Sev-1 issue.

---

## Supported Versions

| Version | Status | Security Fixes |
|---|---|---|
| `main` / `1.x` (Active V1) | Supported | Yes |
| `< 1.0` | Unsupported | No |

---

## Reporting a Vulnerability (Private Disclosure)

**Please do NOT report security vulnerabilities through public GitHub Issues, Pull Requests, or Discussions.**

Instead, report vulnerabilities privately via **GitHub Private Vulnerability Reporting (Security Advisories)** on this repository:
1. Open the repository **Security** tab → **Advisories** → **Report a vulnerability**.
2. Include:
   - Affected component/file (e.g., `semantic-cache`, `budget-and-ratelimit`, `sql-cost-guard`, Terraform IAM)
   - Severity assessment and business impact (e.g., cross-tenant leak, budget bypass, SQL injection, SSRF)
   - Minimal reproduction steps or proof-of-concept payload
   - Any suggested mitigation

### Response SLA
- **Initial Acknowledgment:** Within **48 hours**
- **Triage & Severity Classification:** Within **5 business days**
- **Fix & Coordinated Disclosure:** Critical/High issues prioritized for immediate patch and release advisory; credited to the reporter unless anonymity is requested.

---

## Built-In Security & Isolation Controls

Every pull request is gated by automated security controls documented in [CONSTRAINTS.md](./CONSTRAINTS.md) and [docs/SYSTEM_DESIGN.md](./docs/SYSTEM_DESIGN.md):
- **Zero Cross-Tenant Semantic Cache Leakage:** Every L1/L2 cache lookup enforces `tenant_id` + `cache_scope_key` partitioning and is verified by a `0.0%` leak CI canary gate (`evals/run_cache_eval.py`).
- **Hashed API Keys Only:** Tenant keys (`fcp_live_<prefix>_<secret>`) are shown once at mint time and stored exclusively as SHA-256 hashes verified with constant-time comparison (`hmac.compare_digest`).
- **Read-Only SQL AST Guard:** `sqlglot` rejects multi-statement inputs and all DML/DDL (`DROP`, `DELETE`, `UPDATE`, `INSERT`, `MERGE`, `TRUNCATE`) prior to warehouse execution.
- **PII-Free Telemetry:** Raw prompt bodies, completions, and `Authorization` headers are never logged (`LOG_PROMPT_CONTENT=false` by default) and `tenant_id`/`request_id` are banned from Prometheus labels.
- **SSRF Defense:** Upstream provider URLs come strictly from server-side allowlisted configuration (`ALLOWED_UPSTREAM_HOSTS`).
- **Continuous Automated Scanning:** Every PR runs `gitleaks --redact`, `semgrep` (`p/python`, `p/security-audit`), and `osv-scanner` dependency CVE checks (zero High/Critical allowed).

---

## Out of Scope

- Denial-of-service reports requiring unrealistic local hardware exhaustion without bypassing configured rate limits
- Findings in self-configured third-party LLM providers or customer-managed cloud IAM outside `infra/terraform/gcp/`
- Social engineering or physical attacks
