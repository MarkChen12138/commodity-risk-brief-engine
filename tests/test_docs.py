from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_readme_mentions_public_scripts():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in (
        "fetch_source_catalog.py",
        "fetch_context_sources.py",
        "backfill_market_history.py",
        "build_aligned_feature_table.py",
        "run_lead_lag_diagnostics.py",
        "build_report_input.py",
        "render_brief_html.py",
    ):
        assert name in readme

