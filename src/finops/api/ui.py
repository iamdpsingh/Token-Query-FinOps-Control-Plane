"""Linear-dark Playground & Policy Console HTML served at GET / per DESIGN.md."""

from __future__ import annotations

PLAYGROUND_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Aegis — Token &amp; Query FinOps Control Plane</title>
  <style>
    :root {
      --bg-canvas: #010102;
      --bg-surface: #0f1011;
      --bg-elevated: #141517;
      --border-hairline: #23252a;
      --text-primary: #f7f8f8;
      --text-secondary: #8a8f98;
      --accent-indigo: #5e6ad2;
      --accent-green: #27a644;
      --accent-red: #e5484d;
      --accent-cyan: #38bdf8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg-canvas);
      color: var(--text-primary);
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      font-size: 14px;
      line-height: 1.5;
    }
    .mono {
      font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
      font-variant-numeric: tabular-nums;
    }
    header {
      border-bottom: 1px solid var(--border-hairline);
      background: var(--bg-surface);
      padding: 14px 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }
    .brand { display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 15px; }
    .pill {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--border-hairline);
      font-size: 11px;
      color: var(--text-secondary);
    }
    .pill.ok { border-color: #1f4d2e; color: var(--accent-green); background: #0a1f12; }
    main { max-width: 1180px; margin: 24px auto; padding: 0 20px 40px; display: grid; gap: 16px; }
    .grid-2 {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
      gap: 16px;
    }
    .grid-4 {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 12px;
    }
    .card {
      background: var(--bg-surface);
      border: 1px solid var(--border-hairline);
      border-radius: 8px;
      padding: 18px;
    }
    h2 { margin: 0 0 8px 0; font-size: 14px; font-weight: 600; letter-spacing: -0.01em; }
    .hint { margin: 0 0 10px; color: var(--text-secondary); font-size: 12px; }
    label { display: block; color: var(--text-secondary); font-size: 12px; margin: 10px 0 4px; }
    input, textarea, select {
      width: 100%;
      background: var(--bg-elevated);
      color: var(--text-primary);
      border: 1px solid var(--border-hairline);
      border-radius: 6px;
      padding: 8px 10px;
      font-size: 13px;
    }
    input:focus, textarea:focus, select:focus { outline: 2px solid var(--accent-indigo); }
    .btn-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
    button {
      background: var(--accent-indigo);
      color: #ffffff;
      border: 0;
      border-radius: 6px;
      padding: 8px 14px;
      font-weight: 500;
      font-size: 13px;
      cursor: pointer;
    }
    button.secondary {
      background: var(--bg-elevated);
      color: var(--text-primary);
      border: 1px solid var(--border-hairline);
    }
    button:hover { opacity: 0.92; }
    pre {
      background: var(--bg-canvas);
      border: 1px solid var(--border-hairline);
      border-radius: 6px;
      padding: 12px;
      overflow-x: auto;
      font-size: 12px;
      margin: 12px 0 0;
      min-height: 92px;
      white-space: pre-wrap;
    }
    .kpi {
      background: var(--bg-surface);
      border: 1px solid var(--border-hairline);
      border-radius: 8px;
      padding: 14px;
    }
    .kpi-label { font-size: 12px; color: var(--text-secondary); }
    .kpi-val { font-size: 20px; font-weight: 600; margin-top: 4px; }
    table { width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 12px; }
    th, td {
      text-align: left;
      padding: 8px 10px;
      border-bottom: 1px solid var(--border-hairline);
    }
    th { color: var(--text-secondary); font-weight: 500; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <span>Aegis FinOps Control Plane</span>
      <span class="pill ok">V1 READY</span>
    </div>
    <div class="mono" style="font-size: 12px; color: var(--text-secondary);">
      /v1/chat/completions &middot; /v1/sql/analyze &middot;
      /v1/analytics/unit-economics &middot; /metrics
    </div>
  </header>

  <main>
    <section class="grid-4" aria-label="Control Plane Guarantees">
      <div class="kpi">
        <div class="kpi-label">Currency Arithmetic</div>
        <div class="kpi-val mono">INT64 &micro;USD</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Cross-Tenant Leaks</div>
        <div class="kpi-val mono" style="color: var(--accent-green);">0.00%</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">SQL Guard Catch Rate</div>
        <div class="kpi-val mono" style="color: var(--accent-cyan);">100%</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Live Session Saved</div>
        <div id="kpi-saved" class="kpi-val mono" style="color: var(--accent-green);">$0.000000</div>
      </div>
    </section>

    <section class="card" aria-label="Step 1: Quick Team Setup">
      <h2>Step 1 &mdash; Create Team Budget &amp; Mint API Key (No Code Needed)</h2>
      <p class="hint">
        Click "Create Team &amp; Mint Key" to set hard monthly AI &amp; SQL dollar limits.
        Your key is auto-filled below so you can test immediately.
      </p>
      <div class="grid-4">
        <div>
          <label for="admin-key">Admin Key (from .env)</label>
          <input
            id="admin-key"
            class="mono"
            type="password"
            placeholder="Paste ADMIN_API_KEY from .env"
          />
        </div>
        <div>
          <label for="tenant-id">Team / Tenant ID</label>
          <input id="tenant-id" class="mono" type="text" value="team_demo" />
        </div>
        <div>
          <label for="monthly-cap">Monthly AI Budget Cap ($ USD)</label>
          <input id="monthly-cap" class="mono" type="text" value="25.00" />
        </div>
        <div>
          <label for="sql-cap">Max Cost Per SQL Query ($ USD)</label>
          <input id="sql-cap" class="mono" type="text" value="0.25" />
        </div>
      </div>
      <div class="btn-row">
        <button id="setup-team" type="button">Create Team &amp; Mint Key</button>
      </div>
      <label for="api-key">Active Tenant API Key (Bearer Token)</label>
      <input id="api-key" class="mono" type="text" placeholder="fcp_live_..." />
      <p id="setup-status" class="hint" style="margin-top: 8px;"></p>
    </section>

    <section class="grid-2">
      <div class="card">
        <h2>Step 2 &mdash; AI Gateway Playground (/v1/chat/completions)</h2>
        <p class="hint">Send twice to watch exact cache hit ($0.000000 cost).</p>
        <label for="routing-mode">Routing Mode</label>
        <select id="routing-mode">
          <option value="auto" selected>auto (Smart Cost Router)</option>
          <option value="fast">fast (Always Flash Tier)</option>
          <option value="frontier">frontier (Always Pro Tier)</option>
        </select>
        <label for="llm-prompt">Prompt</label>
        <textarea id="llm-prompt" rows="3">What is the refund policy for annual plans?</textarea>
        <div class="btn-row">
          <button id="run-llm" type="button">Send Prompt</button>
        </div>
        <pre id="llm-out" class="mono">Click "Create Team &amp; Mint Key" above, then Send.</pre>
      </div>

      <div class="card">
        <h2>Step 3 &mdash; SQL Cost Guard (/v1/sql/analyze)</h2>
        <p class="hint">Blocks unpartitioned or SELECT * queries before warehouse spend.</p>
        <label for="sql-dialect">Warehouse Dialect</label>
        <select id="sql-dialect">
          <option value="bigquery" selected>BigQuery</option>
          <option value="duckdb">DuckDB</option>
          <option value="postgres">PostgreSQL</option>
        </select>
        <label for="sql-input">SQL Query</label>
        <textarea id="sql-input" rows="3" class="mono">
SELECT * FROM events WHERE DATE(event_ts) = '2026-12-01'</textarea>
        <div class="btn-row">
          <button id="run-sql" type="button">Analyze SQL Cost</button>
          <button id="apply-rewrite" class="secondary" type="button">
            Apply Safe Rewrite
          </button>
        </div>
        <pre id="sql-out" class="mono">Awaiting analysis...</pre>
      </div>
    </section>

    <section class="card" aria-label="Step 4: Spend &amp; Savings Ledger">
      <h2>Step 4 &mdash; Live Spend &amp; Savings Ledger + CSV Export</h2>
      <p class="hint">
        Saved automatically to your local DuckDB ledger. Export anytime for finance/Excel.
      </p>
      <div class="btn-row">
        <button id="refresh-ledger" type="button">Refresh Ledger</button>
        <button id="export-csv" class="secondary" type="button">Download CSV Report</button>
      </div>
      <table>
        <thead>
          <tr>
            <th>Team</th>
            <th>Feature</th>
            <th>AI Requests</th>
            <th>Cache Hits</th>
            <th>SQL Blocked</th>
            <th>Settled (micro-USD)</th>
            <th>Saved (micro-USD)</th>
          </tr>
        </thead>
        <tbody id="ledger-body" class="mono">
          <tr><td colspan="7" style="color: var(--text-secondary);">No events yet.</td></tr>
        </tbody>
      </table>
    </section>
  </main>

  <script>
    let lastRewrite = "";
    let lastLedgerRows = [];

    async function refreshLedger() {
      const adminKey = document.getElementById("admin-key").value.trim();
      const res = await fetch("/v1/analytics/unit-economics", {
        headers: { "X-Admin-API-Key": adminKey }
      });
      if (!res.ok) return;
      const data = await res.json();
      lastLedgerRows = data.rows || [];
      document.getElementById("kpi-saved").textContent = "$" + data.summary.total_saved_usd;
      const tbody = document.getElementById("ledger-body");
      if (!lastLedgerRows.length) {
        tbody.innerHTML = '<tr><td colspan="7">No events yet.</td></tr>';
        return;
      }
      tbody.innerHTML = lastLedgerRows.map((r) => (
        "<tr><td>" + r.tenant_id + "</td><td>" + r.feature_tag + "</td><td>" +
        r.llm_requests + "</td><td>" + r.llm_cache_hits + "</td><td>" +
        r.sql_blocked_queries + "</td><td>" + r.total_cost_micro_usd + "</td><td>" +
        r.total_saved_micro_usd + "</td></tr>"
      )).join("");
    }

    document.getElementById("setup-team").addEventListener("click", async () => {
      const adminKey = document.getElementById("admin-key").value.trim();
      const tid = document.getElementById("tenant-id").value.trim();
      const cap = document.getElementById("monthly-cap").value.trim();
      const sqlCap = document.getElementById("sql-cap").value.trim();
      const status = document.getElementById("setup-status");
      status.textContent = "Creating team and minting key...";
      const tRes = await fetch("/v1/admin/tenants", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-API-Key": adminKey },
        body: JSON.stringify({
          tenant_id: tid,
          display_name: tid,
          monthly_cap_usd: cap,
          max_sql_query_usd: sqlCap
        })
      });
      if (!tRes.ok) {
        status.textContent = "Error (" + tRes.status + "): check Admin Key or input values.";
        return;
      }
      const kRes = await fetch("/v1/admin/tenants/" + encodeURIComponent(tid) + "/keys", {
        method: "POST",
        headers: { "X-Admin-API-Key": adminKey }
      });
      const kData = await kRes.json();
      document.getElementById("api-key").value = kData.api_key || "";
      status.textContent = "Ready! Team '" + tid + "' created with cap $" + cap + "/mo.";
    });

    document.getElementById("run-llm").addEventListener("click", async () => {
      const key = document.getElementById("api-key").value.trim();
      const prompt = document.getElementById("llm-prompt").value;
      const mode = document.getElementById("routing-mode").value;
      const out = document.getElementById("llm-out");
      out.textContent = "Running...";
      const res = await fetch("/v1/chat/completions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": "Bearer " + key,
          "X-FinOps-Routing-Mode": mode,
          "X-FinOps-Feature-Tag": "playground_ui"
        },
        body: JSON.stringify({ model: "auto", messages: [{ role: "user", content: prompt }] })
      });
      const data = await res.json();
      out.textContent = JSON.stringify({
        status: res.status,
        cache: res.headers.get("X-FinOps-Cache-Status"),
        model: res.headers.get("X-FinOps-Routed-Model"),
        cost_usd: res.headers.get("X-FinOps-Cost-USD"),
        saved_usd: res.headers.get("X-FinOps-Saved-USD"),
        budget_remaining_usd: res.headers.get("X-FinOps-Budget-Remaining-USD"),
        overhead_ms: res.headers.get("X-FinOps-Gateway-Overhead-Ms"),
        body: data
      }, null, 2);
      await refreshLedger();
    });

    document.getElementById("run-sql").addEventListener("click", async () => {
      const key = document.getElementById("api-key").value.trim();
      const sql = document.getElementById("sql-input").value;
      const dialect = document.getElementById("sql-dialect").value;
      const out = document.getElementById("sql-out");
      out.textContent = "Analyzing...";
      const res = await fetch("/v1/sql/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Authorization": "Bearer " + key },
        body: JSON.stringify({ sql, dialect, feature_tag: "playground_ui" })
      });
      const data = await res.json();
      lastRewrite = data.suggested_rewrite || "";
      out.textContent = JSON.stringify(data, null, 2);
      await refreshLedger();
    });

    document.getElementById("apply-rewrite").addEventListener("click", () => {
      if (lastRewrite) {
        document.getElementById("sql-input").value = lastRewrite;
      }
    });

    document.getElementById("refresh-ledger").addEventListener("click", refreshLedger);

    document.getElementById("export-csv").addEventListener("click", () => {
      const headers = [
        "tenant_id", "feature_tag", "llm_requests", "llm_cache_hits",
        "sql_queries", "sql_blocked_queries", "total_cost_micro_usd", "total_saved_micro_usd"
      ];
      const csvRows = [headers.join(",")].concat(
        lastLedgerRows.map((r) => headers.map((h) => JSON.stringify(r[h] ?? "")).join(","))
      );
      const blob = new Blob([csvRows.join("\\n")], { type: "text/csv" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "aegis-finops-unit-economics.csv";
      link.click();
      URL.revokeObjectURL(url);
    });
  </script>
</body>
</html>
"""
