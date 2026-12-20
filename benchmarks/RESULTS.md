# Aegis FinOps Control Plane — Replay Benchmark Results

- **Generated:** `2026-12-20 10:39:05 UTC`
- **Deterministic Seed:** `42`
- **Total Requests:** `5,000` (4,500 LLM + 500 SQL)
- **Wall-Clock Duration:** `24.58s` (`203.4 req/s`)
- **Overhead p95:** `11.14 ms` (Gate: `<= 35.0 ms`)

## 1. Control-Plane Latency Breakdown (ms)

| Path | Count | p50 (ms) | p95 (ms) | p99 (ms) |
|------|------:|---------:|---------:|---------:|
| `HIT_L1` (Exact / Single-Flight) | 1,275 | 0.04 | 0.05 | 0.07 |
| `HIT_SEMANTIC` (Guarded L2 Vector) | 493 | 5.68 | 11.85 | 12.78 |
| `MISS` (Budget + Cache + Route) | 2,507 | 4.49 | 11.76 | 12.90 |
| `SQL_ANALYZE` (AST + Scan Estimate) | 500 | 0.41 | 1.72 | 1.86 |

## 2. Financial Savings Breakdown (Exact Integer Micro-USD -> USD)

| Metric | Amount (USD) | Share / Notes |
|--------|-------------:|---------------|
| Baseline Unoptimized LLM + SQL Spend | `$254.545958` | Frontier LLM + unguarded SQL |
| Actual Settled Spend with Aegis | `$1.011176` | Exact integer micro-USD settlement |
| Savings — Semantic Cache (`40.8%` hit rate) | `$0.770651` | L1 exact + guarded L2 + single-flight |
| Savings — Complexity Smart Router | `$0.976561` | Fast tier (`gemini-2.5-flash`) |
| Savings — Blocked Runaway SQL (`150` blocked) | `$251.770050` | Unpartitioned, non-sargable, `SELECT *` |
| **Total Verified Savings** | **`$253.517262`** | **`99.60%` total cost reduction** |

## 3. Reliability & Financial Accuracy Proof

| Guarantee | Measured Result | Target |
|-----------|----------------:|-------:|
| Stampede Coalescing Ratio (`upstream / burst`) | `9/225` (`0.040`) | `<= 0.100` |
| Hard Budget Cap Rejections (`HTTP 402`) | `165` | Enforced |
| Hard Budget Overrun Amount | `$0.000000` | `$0.000000` |
| Ledger vs. DuckDB Reconciliation Delta | `$0.000000` | `$0.000000` |
