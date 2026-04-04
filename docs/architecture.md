# Architecture

The public repository is split into two layers:

## 1. Public Briefing Pipeline

- `scripts/fetch_source_catalog.py`
- `scripts/fetch_context_sources.py`
- `scripts/backfill_market_history.py`
- `scripts/build_aligned_feature_table.py`
- `scripts/run_lead_lag_diagnostics.py`
- `scripts/build_report_input.py`
- `scripts/render_brief_html.py`
- `scripts/render_brief_pdf.py`

This layer produces a public-only `signal_snapshot`, `report_input`, and rendered brief for the `Hormuz Strait` topic.

## 2. Yahoo Finance Data Module

- `src/risk_brief_engine/data_sources/`
- `mapreduce/`

This layer exposes reusable `yfinance` ingestion and Hadoop Streaming profiling/cleaning utilities that originated from the author-owned RBDA work and were repackaged with clean history.

