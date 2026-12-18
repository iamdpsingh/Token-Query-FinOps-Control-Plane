# ADR-002: Tenant-Isolated `pgvector` Semantic Cache with Local ONNX Embeddings and Entity/Slot Guards

## Status
Accepted

## Date
2026-12-18

## Context
Semantic caching can cut 25–40% of repetitive LLM token spend, but naive semantic caches fail in B2B production in three catastrophic ways:
1. **Cross-tenant data leaks:** Global vector indices can return Tenant A's proprietary response to Tenant B.
2. **Semantic collision / wrong answers:** Dense sentence embeddings assign `0.95–0.98` cosine similarity to prompts that differ by a single critical modifier (`"Q3 revenue"` vs `"Q4 revenue"`, `"$50"` vs `"$500"`, `"enable"` vs `"do NOT enable"`, `"ORD-1042"` vs `"ORD-1043"`).
3. **Latency overhead:** Calling an external OpenAI/Vertex embedding API adds 120–250ms per request, blowing our ≤35ms p95 gateway overhead SLO.

## Decision
Implement a **2-Tier, Tenant-Scoped, Guarded Semantic Cache**:
1. **Strict Tenant & Context Isolation:** Partition both L1 Redis exact cache (`sha256`) and L2 PostgreSQL `pgvector` (HNSW `vector_cosine_ops`, `m=16, ef_construction=64`) by `tenant_id` AND `cache_scope_key = sha256(tenant_id || system_prompt_hash || model_policy_id || tools_hash || response_format_hash || temperature_bucket || conversation_prefix_hash)`.
2. **In-Process Local Quantized ONNX Embeddings:** On L1 miss, compute 384-d embeddings locally using **FastEmbed (`BAAI/bge-small-en-v1.5`)** inside a bounded `ThreadPoolExecutor` (~7–13ms p95 CPU, \$0 external API cost).
3. **Deterministic Entity / Temporal / Numeric / Negation Guard:** Retrieve top-`k=3` candidates with cosine similarity `>= τ` (default `0.93`, calibrated on the 500-prompt golden eval sweep). Accept a hit **only** if extracted multisets of temporal tokens, numeric/currency tokens, IDs/codes, and negation polarity markers match identically between incoming and cached prompts.
4. **Eligibility & Single-Flight:** Automatically bypass semantic caching for `temperature > 0.3`, active tool-calling (`tools != null`), or `X-FinOps-Cache-Control: no-cache`. Use Redis `SET NX` + Pub/Sub single-flight coalescing to prevent cache stampedes.

## Alternatives Considered

### Option A: Pure Redis Exact-Match Cache Only
- **Pros:** Zero false positives, <2ms latency, simpler code.
- **Cons:** Misses natural paraphrases (`"How do I rotate my API key?"` vs `"Steps to regenerate my API token"`), cutting achievable savings in half on real customer support/copilot traffic.
- **Rejected:** Leaves 15–25% of B2B token savings on the table.

### Option B: External Managed Vector DB (Pinecone/Qdrant) + OpenAI Embeddings API
- **Pros:** Managed horizontal vector scaling.
- **Cons:** Breaks \$0 local-first requirement (Pinecone), adds 120–250ms network latency for external embeddings, introduces another operational database alongside Postgres, and increases infrastructure spend.
- **Rejected:** PostgreSQL + `pgvector` HNSW already powers operational tenant metadata locally and on Cloud SQL/AlloyDB at ~4–8ms search latency.

### Option C: Cross-Encoder / LLM-as-a-Judge Verification on Every Cache Hit
- **Pros:** Highest semantic nuance.
- **Cons:** Adds 80–400ms latency and GPU/LLM cost on every cache lookup, defeating both latency SLO and FinOps ROI.
- **Rejected:** Deterministic regex/token slot guards execute in `<1ms` CPU and eliminate >98% of dangerous factual collisions (verified via the 500-prompt CI eval gate).

## Consequences
- **Positive:** Zero cross-tenant leakage (enforced by SQL `WHERE` + CI canary test), ≤1.5% false-positive drift, and ~15–30ms total L2 lookup overhead.
- **Positive:** Single Postgres container handles both metadata and vector cache locally and on Cloud SQL.
- **Trade-off:** FastEmbed container image includes a ~120 MB ONNX model artifact (acceptable within our ≤450 MB image ratchet); CPU concurrency must be bounded via `FASTEMBED_QUEUE_LIMIT` with fail-open load shedding.
