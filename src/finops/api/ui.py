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
    main { max-width: 1180px; margin: 24px auto; padding: 0 20px; display: grid; gap: 16px; }
    .grid-2 {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(460px, 1fr));
      gap: 16px;
    }
    .card {
      background: var(--bg-surface);
      border: 1px solid var(--border-hairline);
      border-radius: 8px;
      padding: 18px;
    }
    h2 { margin: 0 0 12px 0; font-size: 14px; font-weight: 600; letter-spacing: -0.01em; }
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
    button {
      margin-top: 12px;
      background: var(--accent-indigo);
      color: #ffffff;
      border: 0;
      border-radius: 6px;
      padding: 8px 14px;
      font-weight: 500;
      font-size: 13px;
      cursor: pointer;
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
    }
    .kpi-row { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
    .kpi {
      background: var(--bg-surface);
      border: 1px solid var(--border-hairline);
      border-radius: 8px;
      padding: 14px;
    }
    .kpi-label { font-size: 12px; color: var(--text-secondary); }
    .kpi-val { font-size: 20px; font-weight: 600; margin-top: 4px; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <span>Aegis FinOps Control Plane</span>
      <span class="pill ok">READY</span>
    </div>
    <div class="mono" style="font-size: 12px; color: var(--text-secondary);">
      /v1/chat/completions &middot; /v1/sql/analyze &middot;
      /v1/analytics/unit-economics &middot; /metrics
    </div>
  </header>

  <main>
    <section class="kpi-row" aria-label="Control Plane Guarantees">
      <div class="kpi">
        <div class="kpi-label">Currency Arithmetic</div>
        <div class="kpi-val mono">INT64 &micro;USD</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Cache Cross-Tenant Leaks</div>
        <div class="kpi-val mono" style="color: var(--accent-green);">0.00%</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">SQL Guard Catch Rate</div>
        <div class="kpi-val mono" style="color: var(--accent-cyan);">100%</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Gateway Overhead Target</div>
        <div class="kpi-val mono">p95 &le; 35ms</div>
      </div>
    </section>

    <section class="card" aria-label="Tenant Credentials">
      <h2>Tenant API Key (Bearer Auth)</h2>
      <label for="api-key">Tenant API Key (minted via POST /v1/admin/tenants/{id}/keys)</label>
      <input id="api-key" class="mono" type="password" placeholder="fcp_live_..." />
    </section>

    <section class="grid-2">
      <div class="card">
        <h2>LLM Gateway Playground (/v1/chat/completions)</h2>
        <label for="llm-prompt">Prompt</label>
        <textarea id="llm-prompt" rows="3">What is the refund policy for annual plans?</textarea>
        <button id="run-llm" type="button">Send Completion</button>
        <pre id="llm-out" class="mono">Awaiting request...</pre>
      </div>

      <div class="card">
        <h2>SQL Cost Guard Playground (/v1/sql/analyze)</h2>
        <label for="sql-input">SQL Query (BigQuery / DuckDB)</label>
        <textarea id="sql-input" rows="3" class="mono">
SELECT * FROM events WHERE DATE(event_ts) = '2026-12-01'</textarea>
        <button id="run-sql" type="button">Analyze SQL Cost</button>
        <pre id="sql-out" class="mono">Awaiting analysis...</pre>
      </div>
    </section>
  </main>

  <script>
    document.getElementById("run-llm").addEventListener("click", async () => {
      const key = document.getElementById("api-key").value.trim();
      const prompt = document.getElementById("llm-prompt").value;
      const out = document.getElementById("llm-out");
      out.textContent = "Running...";
      const res = await fetch("/v1/chat/completions", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Authorization": "Bearer " + key },
        body: JSON.stringify({ model: "auto", messages: [{ role: "user", content: prompt }] })
      });
      const data = await res.json();
      out.textContent = JSON.stringify({
        status: res.status,
        cache: res.headers.get("X-FinOps-Cache-Status"),
        model: res.headers.get("X-FinOps-Routed-Model"),
        cost_usd: res.headers.get("X-FinOps-Cost-USD"),
        saved_usd: res.headers.get("X-FinOps-Saved-USD"),
        body: data
      }, null, 2);
    });

    document.getElementById("run-sql").addEventListener("click", async () => {
      const key = document.getElementById("api-key").value.trim();
      const sql = document.getElementById("sql-input").value;
      const out = document.getElementById("sql-out");
      out.textContent = "Analyzing...";
      const res = await fetch("/v1/sql/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Authorization": "Bearer " + key },
        body: JSON.stringify({ sql, dialect: "bigquery" })
      });
      out.textContent = JSON.stringify(await res.json(), null, 2);
    });
  </script>
</body>
</html>
"""
