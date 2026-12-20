# Aegis — Non-Technical Running, Saving & Integration Setup Guide

> **Who this guide is for:** Founders, FinOps/Finance leaders, Product Managers, and Engineers who want to **run Aegis in 3 minutes at \$0**, **save spend/savings reports to Excel/CSV**, or **connect an existing AI app or SQL warehouse** without reading source code.

---

## 1. What Aegis Does (Plain English)

Companies lose money in two invisible ways:
1. **AI (LLM) Bill Leaks:** Users ask the same or nearly identical questions repeatedly, simple tasks accidentally hit expensive frontier models, or a bug loops and burns thousands of dollars overnight.
2. **Data Warehouse (SQL) Bill Leaks:** An analyst or BI dashboard runs `SELECT *` on a 500 GB table without a date filter, burning dollars per click.

**Aegis sits safely in front of both** and automatically:
- **Reuses safe answers** via a tenant-isolated semantic cache (with strict safety guards so different order IDs, dates, dollar amounts, or teams NEVER mix).
- **Routes simple prompts** to fast, low-cost models and **complex prompts** to frontier models.
- **Stops runaway spend at the exact penny** using hard monthly dollar caps (integer micro-USD math — zero rounding drift).
- **Blocks expensive SQL queries before they run** and shows a copy-paste **Safe Rewrite**.
- **Saves every penny spent and saved** into one unified ledger you can download as CSV or view in Grafana.

---

## 2. Project Folder Map (Where Everything Lives)

| Folder / File | What It Contains (Plain English) |
|---|---|
| `src/finops/` | The core Aegis application (AI Gateway, SQL Guard, Budget Engine, Web Console) |
| `data/` *(created automatically)* | Where your local ledger database (`finops_ledger.duckdb`) is saved when running locally |
| `scripts/demo.py` | 1-command `$0` end-to-end demo proving caching, routing, SQL blocking, and savings |
| `evals/` | Automated safety tests (500-prompt cache safety test + 100-query SQL guard test) |
| `benchmarks/RESULTS.md` | Real verified performance & savings numbers from a 5,000-request replay |
| `warehouse/dbt/` | Finance reporting tables (`fct_llm_spend`, `fct_warehouse_scans`, `mart_tenant_unit_economics`) |
| `infra/docker/` | Optional Docker Compose stack (Postgres, Redis, Prometheus, pre-built Grafana dashboard) |
| `infra/terraform/gcp/` | Production Google Cloud deployment templates (Cloud Run, BigQuery, Vertex AI, Redis, Postgres) |
| `Dockerfile` | Production container recipe for running Aegis in Docker or Google Cloud Run |
| `.env.example` | Configuration template (copy to `.env` to change keys, budgets, or cloud settings) |

---

## 3. Quick Start in 3 Minutes (\$0 Cost, No Cloud Account Needed)

### Step A — Install Prerequisites (One-Time Only)
1. **Python 3.12+** — download from [python.org](https://www.python.org/downloads/) (on Windows, check *"Add Python to PATH"*).
2. **`uv` (fast Python package installer):**
   - **Mac / Linux** (open Terminal):
     ```bash
     curl -LsSf https://astral.sh/uv/install.sh | sh
     ```
   - **Windows** (open PowerShell):
     ```powershell
     powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
     ```

### Step B — Download & Install Aegis
Open Terminal / PowerShell and run:
```bash
git clone https://github.com/iamdpsingh/Token-Query-FinOps-Control-Plane.git
cd Token-Query-FinOps-Control-Plane
cp .env.example .env
uv sync --extra dev
```

### Step C — Run the 60-Second Proof Demo (\$0)
```bash
make demo
# (Windows PowerShell alternative: uv run python scripts/demo.py)
```
You will immediately see two isolated teams created, an exact cache hit (`$0.000000`), an order-ID safety guard check, a blocked runaway SQL query with a safe rewrite, and the live savings summary.

### Step D — Launch the Visual Web Console (No Code Needed)
```bash
make run
# (Windows PowerShell alternative: uv run uvicorn finops.api.app:create_app --factory --host 0.0.0.0 --port 8000)
```
Now open your browser to: **http://localhost:8000**

---

## 4. Using the Web Console Visually (Step-by-Step)

Once **http://localhost:8000** is open:

1. **Step 1 — Create Team Budget & Mint API Key:**
   - Open your `.env` file and copy the value of `ADMIN_API_KEY` (the local dev value provided in `.env.example`).
   - Paste it into **Admin Key** in the console.
   - Enter a **Team / Tenant ID** (e.g., `marketing_team`), a **Monthly AI Budget Cap** (e.g., `25.00`), and a **Max Cost Per SQL Query** (e.g., `0.25`).
   - Click **Create Team & Mint Key**. Your new `fcp_live_...` key appears automatically in **Active Tenant API Key** — **copy and save it somewhere safe** (like 1Password), because Aegis stores only a one-way SHA-256 hash.
2. **Step 2 — Test AI Prompts & Watch Cache Savings:**
   - Click **Send Prompt** once → notice `"cache": "MISS"` and a small cost (`$0.000029`).
   - Click **Send Prompt** a second time → notice `"cache": "HIT_L1"` and **`"cost_usd": "0.000000"`**!
3. **Step 3 — Test the SQL Cost Guard & Safe Rewrite:**
   - Click **Analyze SQL Cost** on the default runaway query (`SELECT * FROM events WHERE DATE(event_ts) = '2026-12-01'`).
   - Aegis returns `"verdict": "BLOCKED"`, shows the exact dollars prevented, and prints a **`suggested_rewrite`**.
   - Click **Apply Safe Rewrite**, then click **Analyze SQL Cost** again → watch it pass as `"verdict": "ALLOWED"`.
4. **Step 4 — View & Save Your Spend/Savings Report:**
   - Click **Refresh Ledger** to see totals per team and feature.
   - Click **Download CSV Report** to save `aegis-finops-unit-economics.csv` directly to your computer (opens directly in Excel or Google Sheets).

---

## 5. How Data Is Saved, Exported & Backed Up

| What You Want to Save | Where It Lives / How to Save It |
|---|---|
| **All AI & SQL spend events (local server)** | Automatically saved on disk at `./data/finops_ledger.duckdb` (configured via `DUCKDB_PATH` in `.env`). Copy this file anytime to back it up. |
| **Excel / Google Sheets summary report** | Click **Download CSV Report** in Step 4 at `http://localhost:8000`. |
| **JSON report for automated billing / dashboards** | Call `GET http://localhost:8000/v1/analytics/unit-economics` with `X-Admin-API-Key` (all teams) or `Authorization: Bearer fcp_live_...` (single team). |
| **Benchmark evidence report** | Run `make benchmark` → saves a fresh Markdown report to [benchmarks/RESULTS.md](../benchmarks/RESULTS.md). |
| **Live Grafana dashboards (with Docker)** | Run `make up` → open **http://localhost:3000** (pre-provisioned *Aegis — Token & Query FinOps Control Plane* dashboard). |

> **Tip — Resetting Local Data:** Stop the server (`Ctrl+C`), delete `./data/finops_ledger.duckdb`, and run `make run` again for a completely fresh ledger.

---

## 6. Integration Setup Guide (Connect Your Real Apps & Tools)

### 6.1 Python Apps (OpenAI SDK — 2-Line Change)
Because Aegis implements the OpenAI Chat Completions API (sync + SSE streaming), you only change `base_url` and `api_key`:

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8000/v1",
    api_key=os.environ["AEGIS_API_KEY"],  # Paste your minted fcp_live key into AEGIS_API_KEY
    default_headers={
        "X-FinOps-Feature-Tag": "customer_support_chat",
        "X-FinOps-Routing-Mode": "auto",  # auto | fast | frontier
    },
)

response = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "What is our refund policy?"}],
)
print(response.choices[0].message.content)
```

### 6.2 Node.js / TypeScript Apps (OpenAI SDK)
```typescript
import OpenAI from "openai";

const client = new OpenAI({
  baseURL: "http://localhost:8000/v1",
  apiKey: process.env.AEGIS_API_KEY,
  defaultHeaders: { "X-FinOps-Feature-Tag": "docs_assistant" },
});

const res = await client.chat.completions.create({
  model: "auto",
  messages: [{ role: "user", content: "Summarize our SLA terms." }],
});
console.log(res.choices[0].message.content);
```

### 6.3 Any Language / Automation Tool (`curl` / Zapier / n8n / Make)
```bash
export AEGIS_API_KEY="<paste-your-minted-key>"

# AI Chat Completion with Idempotency-Key (safe against retries)
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $AEGIS_API_KEY" \
  -H "Idempotency-Key: req-unique-001" \
  -H "X-FinOps-Feature-Tag: email_drafter" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Draft a polite invoice reminder."}]}'

# Pre-Check a Warehouse SQL Query Before Running It
curl -X POST http://localhost:8000/v1/sql/analyze \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $AEGIS_API_KEY" \
  -d '{"sql":"SELECT * FROM events WHERE DATE(event_ts) = '\''2026-12-01'\''","dialect":"bigquery"}'
```

### 6.4 Using Real Local AI Models with Ollama (Optional, Still \$0)
1. Install [Ollama](https://ollama.com) and pull a model: `ollama pull llama3.2:3b`.
2. In `.env`, set:
   ```dotenv
   CLOUD_PROVIDER=local
   LLM_BACKEND=ollama
   OLLAMA_BASE_URL=http://localhost:11434
   ```
3. Restart `make run`.

### 6.5 Deploying to Production on Google Cloud (GCP) in Under 30 Minutes
Aegis swaps from local mode to full GCP production (Cloud Run + Vertex AI Gemini + BigQuery + Memorystore Redis + Cloud SQL `pgvector` + Pub/Sub + Secret Manager) via **one environment variable (`CLOUD_PROVIDER=gcp`)** and our pre-validated Terraform modules:

1. **Build & Push Container Image** (uses our root [Dockerfile](../Dockerfile)):
   ```bash
   gcloud builds submit --tag us-central1-docker.pkg.dev/YOUR_PROJECT/aegis/control-plane:v1.0.0 .
   ```
2. **Validate & Apply Terraform** ([infra/terraform/gcp/](../infra/terraform/gcp/)):
   ```bash
   cd infra/terraform/gcp
   terraform init
   terraform plan -var="project_id=YOUR_PROJECT" -var="container_image=us-central1-docker.pkg.dev/YOUR_PROJECT/aegis/control-plane:v1.0.0"
   terraform apply -var="project_id=YOUR_PROJECT" -var="container_image=us-central1-docker.pkg.dev/YOUR_PROJECT/aegis/control-plane:v1.0.0"
   ```
3. **Store Your Production Admin Key in Secret Manager:**
   ```bash
   printf '%s' "$ADMIN_API_KEY" | gcloud secrets versions add aegis-admin-api-key-prod --data-file=-
   ```
4. **Build Production BigQuery Unit-Economics Tables (dbt):**
   ```bash
   export GCP_PROJECT_ID=YOUR_PROJECT
   dbt build --project-dir warehouse/dbt --profiles-dir warehouse/dbt --target gcp
   ```

---

## 7. Key `.env` Configuration Reference

| Variable | Default | Plain-English Meaning |
|---|---|---|
| `CLOUD_PROVIDER` | `local` | `local` (\$0 on your laptop/Docker) or `gcp` (Vertex AI + BigQuery + Pub/Sub) |
| `ADMIN_API_KEY` | *(set in `.env`)* | Master key for creating teams, minting/revoking keys, and viewing all-team reports — **change in production!** |
| `LLM_BACKEND` | `mock` | `mock` (instant `$0` deterministic testing), `ollama` (local open models), or `vertex` (GCP) |
| `DUCKDB_PATH` | `./data/finops_ledger.duckdb` | File path where local spend & savings history is saved on disk |
| `DEFAULT_CACHE_SIMILARITY_TAU` | `0.93` | Semantic cache match strictness (`0.93` gives `0.00%` guarded drift in our 500-prompt eval) |
| `LOG_PROMPT_CONTENT` | `false` | Keeps user prompts and SQL private (never written to logs; strictly locked `false` in production) |
| `GCP_PROJECT_ID` | *(empty)* | Required only when `CLOUD_PROVIDER=gcp` |

---

## 8. Plain-English Troubleshooting FAQ

| Symptom / HTTP Code | What Happened | How to Fix It |
|---|---|---|
| **`401 UNAUTHORIZED`** | Missing, mistyped, or revoked API key | Re-check `ADMIN_API_KEY` (for Step 1) or mint a fresh `fcp_live_...` key for your team. |
| **`402 BUDGET_EXCEEDED`** | The team hit its hard monthly AI dollar cap | Working as designed! Increase `monthly_cap_usd` in Step 1 (`POST /v1/admin/tenants`) to allow more spend. |
| **`403 SQL_POLICY_BLOCKED`** | SQL query was missing a date filter, used `SELECT *`, `CROSS JOIN`, or exceeded the per-query dollar limit | Copy the `suggested_rewrite` from the response (or click **Apply Safe Rewrite** in the console). |
| **`422 IDEMPOTENCY_KEY_REUSED`** | Same `Idempotency-Key` header was reused with a different prompt | Generate a new unique `Idempotency-Key` per distinct user action. |
| **`429 RATE_LIMIT_EXCEEDED`** | Team exceeded requests-per-minute (RPM) or tokens-per-minute (TPM) | Wait the number of seconds shown in the `Retry-After` response header or raise `rpm_limit`. |
| **Port `8000` already in use** | Another program is using port 8000 | Start Aegis on port `8001`: `uv run uvicorn finops.api.app:create_app --factory --port 8001`. |

---

## 9. Need Deeper Technical Specs?

- **Architecture & Threat Model:** [SYSTEM_DESIGN.md](./SYSTEM_DESIGN.md)
- **Full REST/SSE & Python Port Contracts:** [API_CONTRACTS.md](./API_CONTRACTS.md)
- **End-to-End Visual Flows:** [FLOW.md](../FLOW.md)
- **Quality Bar & CI Gates:** [CONSTRAINTS.md](../CONSTRAINTS.md)
- **On-Call Runbooks & Alerts:** [OBSERVABILITY_AND_RUNBOOKS.md](./OBSERVABILITY_AND_RUNBOOKS.md)
- **5,000-Request Benchmark Results:** [benchmarks/RESULTS.md](../benchmarks/RESULTS.md)
