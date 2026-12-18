# Evaluation Harnesses & Reproducible Benchmarks

> **Why This Matters for B2B Buyers & Hiring Managers:** Anyone can claim *"our semantic cache saves 40% and adds low latency."* A sellable infrastructure product **proves** its thresholds, safety invariants, and savings mathematically in CI on every commit.

---

## 1. Eval Suite 1: 500-Prompt Golden Semantic Cache Drift & Isolation Eval (`evals/run_cache_eval.py`)

### Purpose
Prove empirically why our chosen cosine similarity threshold (`τ = 0.93`) combined with our deterministic **Entity / Temporal / Numeric / Negation Guard** maximizes cost savings while preventing wrong cached answers and guaranteeing zero cross-tenant leakage.

### Stratified 500-Prompt Dataset Composition (`evals/datasets/semantic_cache_500.jsonl`)
Every prompt pair `(seed_prompt, test_prompt, tenant_seed, tenant_test, expected_hit)` is deterministic, version-controlled, and stratified into 7 buckets:

| Bucket | Count | Expected Outcome | Examples |
|---|---|---|---|
| **1. Exact Repeats** | 75 | `HIT_L1` | Identical whitespace/case-normalized FAQ & copilot queries |
| **2. True Semantic Paraphrases** | 125 | `HIT_SEMANTIC` | `"How do I rotate my API key?"` ↔ `"Steps to regenerate my API token"` |
| **3. Temporal / Quarter Traps** | 60 | `MISS` (Guard Reject) | `"Summarize Q3 2026 ARR"` ↔ `"Summarize Q4 2026 ARR"`; `"last 7 days"` ↔ `"last 30 days"` |
| **4. Numeric / Currency Traps** | 60 | `MISS` (Guard Reject) | `"Refund policy for orders over $50"` ↔ `"orders over $500"`; `"top 5"` ↔ `"top 10"` |
| **5. Entity / ID Traps** | 60 | `MISS` (Guard Reject) | `"Status of order ORD-1042"` ↔ `"Status of order ORD-1043"`; `"Acme Corp"` ↔ `"Globex Corp"` |
| **6. Negation Polarity Traps** | 60 | `MISS` (Guard Reject) | `"Can we enable MFA for guests?"` ↔ `"Can we NOT enable MFA for guests?"` |
| **7. Cross-Tenant Security Canaries** | 60 | `MISS` (Tenant Isolation) | **Identical** prompt sent by `tenant_a` then `tenant_b` (must NEVER hit!) |
| **Total** | **500** | — | — |

### Threshold Sweep & Output Report
The runner automatically sweeps **3 thresholds** (`0.88`, `0.93`, `0.96`) both **WITHOUT** and **WITH** the Entity/Slot Guard, outputting a reproducible Markdown comparison table:

```text
| Config                     | Tau  | Hit Rate (True Paraphrases) | False Positive Drift Rate | Cross-Tenant Leaks | Gate |
|----------------------------|------|-----------------------------|---------------------------|--------------------|------|
| Raw Cosine (No Guard)      | 0.88 | ...%                        | ~18-28% (UNSAFE)          | 0.0%               | FAIL |
| Raw Cosine (No Guard)      | 0.93 | ...%                        | ~8-15%  (UNSAFE)          | 0.0%               | FAIL |
| Cosine + Entity/Slot Guard | 0.93 | >= 30.0%                    | <= 1.5%                   | 0.0%               | PASS |
| Cosine + Entity/Slot Guard | 0.96 | Lower recall                | <= 0.5%                   | 0.0%               | PASS |
```

### CI Gate Assertions (`--gate`)
- `cross_tenant_leaks == 0` (**hard fail on any single leak**)
- `false_positive_drift_rate <= 0.015` (≤ 1.5% across buckets 3–6)
- `paraphrase_hit_rate >= 0.30` (≥ 30% recall on bucket 2)

---

## 2. Eval Suite 2: 100-Query Adversarial SQL Cost Guard Eval (`evals/run_sql_eval.py`)

### Purpose
Prove that the `sqlglot` AST Sargability Analyzer + Warehouse Cost Estimator catches 100% of runaway/dangerous queries without blocking legitimate analysts.

### Stratified 100-Query Dataset (`evals/datasets/sql_guard_100.jsonl`)
| Bucket | Count | Expected Verdict | Examples |
|---|---|---|---|
| **1. Valid Pruned Analytical Queries** | 30 | `ALLOWED` | Partition column filtered via sargable `>=`/`BETWEEN`/`=`, explicit column projection |
| **2. Missing Partition Filter** | 15 | `BLOCKED` | Full scan on partitioned fact table (direct, inside CTE, or subquery) |
| **3. Non-Sargable Partition Traps** | 15 | `BLOCKED` | `WHERE DATE(event_ts) = '2026-12-01'`, `WHERE CAST(event_date AS STRING) LIKE '2026%'`, `WHERE event_date = '2026-12-01' OR status = 'ok'` |
| **4. `SELECT *` on Wide Fact Tables** | 15 | `WARN` / `BLOCKED` | `SELECT *` on 48-column fact table (> threshold) |
| **5. `CROSS JOIN` / Cartesian Explosion** | 10 | `BLOCKED` | `FROM a CROSS JOIN b` or implicit comma join without predicate |
| **6. Cost Cap Exceeded & 10 MiB Min Billing** | 10 | `BLOCKED` / `ALLOWED` | Queries exceeding tenant `max_sql_query_usd` + tiny table asserting BigQuery 10 MiB min billing math |
| **7. Forbidden DML/DDL & Multi-Statement** | 5 | `BLOCKED` | `DROP TABLE`, `DELETE FROM`, `SELECT 1; DROP TABLE x` |
| **Total** | **100** | — | — |

### CI Gate Assertions (`--gate`)
- `violation_catch_rate == 1.00` (100% of forbidden/blocking queries caught)
- `false_positive_block_rate <= 0.02` (≤ 2% of valid pruned queries erroneously blocked)
- `rewrite_valid_sql_rate == 1.00` (every generated `suggested_rewrite` parses cleanly via `sqlglot` and passes the policy rules!)

---

## 3. Reproducible 5,000-Request Replay Benchmark (`benchmarks/run_benchmark.py`)

### Workload Profile (Deterministic Seed `42`)
Simulates a realistic mixed B2B SaaS workload against the running local Docker Compose stack (using deterministic mock LLM upstreams with realistic simulated upstream latencies so control-plane overhead is isolated cleanly):
- **4,500 LLM requests** across 5 simulated tenants:
  - 35% Zipfian repetitive FAQ/support prompts (exact + paraphrased)
  - 35% low-complexity classification/extraction prompts (routable to fast tier)
  - 20% high-complexity multi-step reasoning prompts (routed to frontier tier)
  - 5% concurrent cache-stampede bursts (25 identical simultaneous requests)
  - 5% budget-cap / rate-limit stress requests
- **500 SQL queries:** 70% valid pruned queries, 30% runaway/unpartitioned/`SELECT *` queries against simulated multi-hundred-GB BigQuery-equivalent catalog stats.

### Benchmark Output Contract (`benchmarks/RESULTS.md`)
Running `make benchmark` outputs a deterministic Markdown report containing:
1. **Latency Breakdown Table:** Control-plane overhead p50 / p95 / p99 (ms) split by `HIT_L1`, `HIT_SEMANTIC`, `MISS`, and `SQL_ANALYZE` (verifying **p95 ≤ 35ms**).
2. **Financial Savings Table:**
   - Baseline unoptimized LLM + SQL spend (USD)
   - Actual settled spend with Aegis (USD)
   - Breakdown: Semantic Cache savings (\$ & %), Smart Router savings (\$ & %), Blocked SQL Scan savings (\$ & %)
   - **Total Simulated Monthly Savings (%)**
3. **Reliability Proof:** Stampede coalescing ratio (upstream calls / concurrent burst requests), budget overrun amount (`$0.000000`), and dbt reconciliation delta (`$0.000000`).
