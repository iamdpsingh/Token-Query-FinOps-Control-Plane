---
version: "1.0"
name: Aegis-FinOps-Design-System
baseReference: "VoltAgent/awesome-design-md — linear.app (adapted for B2B FinOps Control Plane & Grafana Dashboards)"
description: "A precision dark-canvas engineering control plane inspired by Linear's four-step charcoal surface ladder (#010102 → #0f1011 → #141516 → #18191a), hairline borders (#23252a), single lavender-blue focus accent (#5e6ad2), and high-legibility tabular monospace metrics for real-time LLM token & warehouse SQL spend governance."

colors:
  primary: "#5e6ad2"
  on-primary: "#ffffff"
  primary-hover: "#828fff"
  primary-focus: "#5e69d1"
  ink: "#f7f8f8"
  ink-muted: "#d0d6e0"
  ink-subtle: "#8a8f98"
  ink-tertiary: "#62666d"
  canvas: "#010102"
  surface-1: "#0f1011"
  surface-2: "#141516"
  surface-3: "#18191a"
  surface-4: "#191a1b"
  hairline: "#23252a"
  hairline-strong: "#34343a"
  hairline-tertiary: "#3e3e44"
  # FinOps Domain Semantic Accents (restricted strictly to status pills, budget meters, and chart series)
  semantic-ok: "#27a644"
  semantic-warn: "#e5a00d"
  semantic-danger: "#e5484d"
  semantic-cache-hit: "#38bdf8"
  semantic-overlay: "#000000"

typography:
  display-md:
    fontFamily: "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: 32px
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: -0.8px
  headline:
    fontFamily: "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: 22px
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: -0.4px
  card-title:
    fontFamily: "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: 15px
    fontWeight: 500
    lineHeight: 1.35
    letterSpacing: -0.15px
  body:
    fontFamily: "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.50
    letterSpacing: 0
  caption:
    fontFamily: "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.40
    letterSpacing: 0
  eyebrow:
    fontFamily: "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: 11px
    fontWeight: 500
    lineHeight: 1.30
    letterSpacing: 0.5px
  kpi-figure:
    fontFamily: "JetBrains Mono, ui-monospace, SF Mono, Menlo, monospace"
    fontSize: 28px
    fontWeight: 500
    lineHeight: 1.15
    letterSpacing: -0.5px
    fontVariantNumeric: "tabular-nums"
  mono:
    fontFamily: "JetBrains Mono, ui-monospace, SF Mono, Menlo, monospace"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.50
    letterSpacing: 0
    fontVariantNumeric: "tabular-nums"

rounded:
  xs: 4px
  sm: 6px
  md: 8px
  lg: 12px
  pill: 9999px

spacing:
  xxs: 4px
  xs: 8px
  sm: 12px
  md: 16px
  lg: 24px
  xl: 32px
  xxl: 48px
---

# DESIGN.md — Aegis FinOps Control Plane Visual System

> Adapted from the curated **Linear (`linear.app`)** specification in `awesome-design-md`, tuned specifically for an engineering-grade **AI + Warehouse FinOps Control Plane** (Admin Playground Console, SQL Policy Inspector, and Grafana Dashboard theming).

---

## 1. Visual Theme & Aesthetic Direction

Aegis is a mission-critical financial infrastructure tool for CTOs, AI Infra Leads, and Data Platform Engineers. It avoids noisy gradients, neon marketing fluff, or heavy drop shadows. Hierarchy is established exclusively through:
- **Near-black anchor canvas (`#010102`)** paired with a strict **4-step charcoal surface ladder** (`#0f1011` → `#141516` → `#18191a` → `#191a1b`).
- **1px hairline borders (`#23252a` / `#34343a`)** rather than drop shadows.
- **Scarce chromatic signaling:** Lavender-blue (`#5e6ad2`) marks only the brand mark, primary CTA, active nav indicator, and keyboard focus rings. Semantic status hues (`#27a644` OK/Saved, `#e5a00d` Budget ≥80% Warn, `#e5484d` Hard Cap / Blocked SQL, `#38bdf8` Semantic Cache Hit) appear **exclusively** on telemetry badges, budget gauges, and chart series.
- **Financial precision:** Every currency amount (`$1,428.34`), token count (`482,910`), byte estimate (`142.8 GiB`), and latency (`18.4 ms`) renders in `JetBrains Mono` with `font-variant-numeric: tabular-nums` so table columns align vertically to the pixel.

---

## 2. Color Palette & WCAG 2.2 AA Contrast

| Role | Token | Hex | Contrast vs `surface-1` (`#0f1011`) | Usage |
|---|---|---|---|---|
| Canvas | `colors.canvas` | `#010102` | — | Page background, app shell frame |
| Surface 1 | `colors.surface-1` | `#0f1011` | — | KPI cards, SQL inspector panel, ledger tables |
| Surface 2 | `colors.surface-2` | `#141516` | — | Hovered rows, selected tabs, code diff blocks |
| Surface 3 | `colors.surface-3` | `#18191a` | — | Dropdowns, popovers, sticky table headers |
| Hairline | `colors.hairline` | `#23252a` | — | 1px card borders, table row dividers |
| Primary Ink | `colors.ink` | `#f7f8f8` | **17.9:1 (AAA)** | Headings, KPI figures, primary table values |
| Muted Ink | `colors.ink-muted` | `#d0d6e0` | **13.1:1 (AAA)** | Secondary labels, SQL snippets |
| Subtle Ink | `colors.ink-subtle` | `#8a8f98` | **5.9:1 (AA)** | Axis labels, timestamps, column headers |
| Brand Primary | `colors.primary` | `#5e6ad2` | **4.6:1 (AA w/ white text)** | Primary CTA, focus rings, active tab indicator |
| Savings / OK | `colors.semantic-ok` | `#27a644` | **6.1:1 (AA)** | Cost saved delta, `ALLOWED` SQL status, healthy CB |
| Budget Warning | `colors.semantic-warn` | `#e5a00d` | **9.4:1 (AAA)** | Budget ≥80% utilization, degraded/half-open CB |
| Blocked / Hard Cap | `colors.semantic-danger` | `#e5484d` | **4.8:1 (AA)** | `402` Hard Cap hit, `BLOCKED` SQL scan, open CB |
| Semantic Cache Hit | `colors.semantic-cache-hit` | `#38bdf8` | **9.8:1 (AAA)** | `HIT_L1` / `HIT_SEMANTIC` badges and chart series |

---

## 3. Typography Rules

- **UI Sans:** `Inter` (fallback `-apple-system, system-ui, Segoe UI`) — weights `400`, `500`, `600` only (avoid heavy `700+` marketing bold).
- **Financial & Technical Mono:** `JetBrains Mono` (fallback `ui-monospace, SF Mono, Menlo`) with `tabular-nums` for all USD figures, token counts, latencies, SQL AST snippets, and request IDs.
- **Eyebrows:** `11px`, uppercase, `+0.5px` tracking, `colors.ink-subtle` above KPI numbers (e.g., `MONTHLY SAVINGS (MTD)`).

---

## 4. Core Component Specifications

### KPI Summary Card (`kpi-card`)
- Surface: `colors.surface-1` (`#0f1011`), border `1px solid #23252a`, radius `12px`, padding `20px`.
- Structure: `eyebrow` label top-left → `kpi-figure` (`28px` mono) → compact delta pill bottom-left (`semantic-ok` for savings, `semantic-danger` for overrun risk).

### Tenant Budget Utilization Bar (`budget-meter`)
- Track: `colors.surface-3` (`#18191a`), height `6px`, radius `9999px`.
- Fill: `colors.primary` (<80%), `colors.semantic-warn` (80–95%), `colors.semantic-danger` (>95% / hard-capped).
- Always displays both exact dollar numbers (`$412.50 / $500.00`) and percentage (`82.5%`) — never color alone (WCAG 1.4.1).

### SQL Cost Interceptor Panel (`sql-guard-card`)
- Split layout on desktop (≥1024px): Left = Monospace SQL editor + dialect selector (`duckdb` / `bigquery`); Right = Verdict banner (`ALLOWED` / `WARN` / `BLOCKED`), Estimated Bytes & USD (`tabular-nums`), Violation badges (e.g., `MISSING_PARTITION_FILTER`, `NON_SARGABLE_PREDICATE`, `SELECT_STAR_WIDE_TABLE`), and side-by-side Suggested Rewrite Diff.

### Status & Route Badges (`status-badge`)
- Radius `9999px`, padding `2px 8px`, `12px` mono text, `1px` tinted hairline border, subtle 12% alpha fill:
  - `CACHE_HIT_L1` / `CACHE_HIT_SEMANTIC` → `#38bdf8`
  - `ROUTED_FAST` → `#27a644`
  - `ROUTED_FRONTIER` → `#5e6ad2`
  - `FALLBACK_USED` → `#e5a00d`
  - `BLOCKED_BUDGET` / `BLOCKED_SQL` → `#e5484d`

### Data Table (`ledger-table`)
- Sticky header on `surface-2`, `11px` uppercase `ink-subtle`, `1px` `hairline` bottom border.
- Row height `40px` (dense engineering mode), hover shifts row to `surface-2`, numeric columns right-aligned in `mono` `tabular-nums`.

---

## 5. Layout, Responsive Behavior & Accessibility

- **App Shell:** Left fixed rail (`220px` desktop, collapsible drawer <1024px) on `canvas` with `1px` right `hairline`; main workspace max-width `1440px`, `24px` outer padding, `16px` card gutters.
- **KPI Strip:** 4-up at ≥1280px → 2-up at 768–1279px → 1-up <768px.
- **Keyboard & Focus:** Every interactive control MUST display a `2px solid #5e69d1` focus-visible ring (`offset: 2px`). All actions reachable via keyboard (`Tab`, `Enter`, `Esc`).
- **Non-Color Signifiers:** Every status pill pairs color with an explicit text label + icon so colorblind operators never rely on hue alone.

---

## 6. Do's and Don'ts

- **DO** enforce `tabular-nums` on every financial, token, byte, and latency column.
- **DO** align Grafana panel themes (dark mode, `#0f1011` panel bg, `#23252a` gridlines, `#38bdf8`/`#5e6ad2`/`#27a644`/`#e5484d` series palette) with this token set so Grafana and the Admin UI feel like one unified commercial product.
- **DON'T** add decorative background gradients, glow cards, or drop shadows.
- **DON'T** omit text labels from budget/SQL status indicators or drop contrast below WCAG 2.2 AA (`4.5:1`).
- **DON'T** override functional, security, or accessibility constraints for visual aesthetics.
