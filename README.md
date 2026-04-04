# Commodity Risk Brief Engine

`commodity-risk-brief-engine` is a public research pipeline for turning public market data, public news flow, public social signals, and public oil proxies into a compact geopolitical commodity risk brief.

Version 1 is intentionally scoped to the **Hormuz Strait** topic. This repository is a clean public build and does **not** include any private user-behavior layer, internal pricing layer, local private dependency, or inherited RBDA git history.

## What This Repository Does

The pipeline assembles a public-only briefing workflow:

- fetches source catalogs from `Polymarket`, `Kalshi`, `GDELT`, and `Google News RSS`
- fetches context data from `Reddit`, `Hacker News`, and `Yahoo Finance` oil proxies
- backfills market history for public contract families
- builds a 1-hour aligned feature table
- runs lightweight lead-lag diagnostics
- builds report objects for downstream rendering
- renders a 6-page HTML/PDF public brief
- includes a reusable `yfinance + Hadoop Streaming MapReduce` submodule extracted from the author-owned portion of the original RBDA work

## Public Data Boundary

This public release only uses public or openly queryable sources. It explicitly excludes:

- private user-behavior inputs
- internal LMSR or product-market data
- private hostnames, SSH flows, internal databases, and local private repositories
- secrets, `.env` history, and course submission bundles
- bulk cached datasets, generated artifacts, and large output folders

If `OPENAI_API_KEY` is not set, the report-generation layer falls back to deterministic local summaries. The public pipeline remains runnable without any private credentials.

## Installation

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

Optional AI enhancement:

```bash
export OPENAI_API_KEY=your_key_here
```

## Repository Layout

```text
commodity-risk-brief-engine/
  configs/      Public topic config and role mapping
  docs/         Architecture and MapReduce notes
  examples/     Small reproducible sample outputs
  mapreduce/    Hadoop Streaming jobs for yfinance cleanup/profile flows
  schemas/      Public report and signal schemas
  scripts/      Command-line entry points
  src/          Core Python package
  templates/    HTML report templates
  tests/        Public regression and smoke tests
```

## Quick Start

Run the full public pipeline from the repository root.

### 1. Fetch the public source catalog

```bash
python scripts/fetch_source_catalog.py
```

### 2. Fetch public context sources

```bash
python scripts/fetch_context_sources.py
```

### 3. Backfill market history

```bash
python scripts/backfill_market_history.py --start-date 2026-03-01
```

### 4. Build the aligned feature table

```bash
python scripts/build_aligned_feature_table.py
```

### 5. Run lead-lag diagnostics

```bash
python scripts/run_lead_lag_diagnostics.py
```

### 6. Build the report objects

```bash
python scripts/build_report_input.py
```

### 7. Render the brief

```bash
python scripts/render_brief_html.py
python scripts/render_brief_pdf.py
```

Generated runtime artifacts are written under local `data/` paths and are intentionally gitignored in the public repository.

## Example Outputs

Small reproducible samples are included under `examples/hormuz_public/`:

- `source_catalog_example.json`
- `context_sources_example.json`
- `signal_snapshot_example.json`
- `report_input_example.json`
- `hormuz_public_brief_example.html`

## Yahoo Finance + MapReduce Module

The repository also includes a standalone `yfinance` ingestion and Hadoop Streaming cleanup flow:

- `src/risk_brief_engine/data_sources/`
- `mapreduce/`
- `docs/mapreduce_commands_yfinance.md`

This module is kept separate from the Hormuz briefing flow so it can be reused for other public market-data workflows.

## Scope Notes

- This repository is a public-only extraction, not a mirror of the original RBDA workspace.
- Version 1 is intentionally single-topic and focuses on Hormuz Strait monitoring.
- The reporting layer is designed around "market vs public signals", not "market vs user" analysis.

## Before Publishing

- Rotate the leaked `FRED_API_KEY` from the original `RBDA/.env` before making any related work public.
- Do not publish the original RBDA git history.
- Do not publish locally generated `data/` or `output/` folders.
