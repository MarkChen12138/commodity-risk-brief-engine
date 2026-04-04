from __future__ import annotations

from pathlib import Path

from jsonschema import validate
from jinja2 import Environment, FileSystemLoader, select_autoescape

from risk_brief_engine.briefing.build_report_input_core import build_report_input, build_signal_snapshot
from risk_brief_engine.briefing.common import load_json
from risk_brief_engine.briefing.render_brief_html_core import build_context


def sample_catalog():
    return {
        "schema_version": "source_catalog.v1",
        "topic_id": "hormuz_strait",
        "as_of_date": "2026-03-28",
        "generated_at": "2026-03-28T12:00:00Z",
        "polymarket": [
            {
                "source": "polymarket",
                "slug": "will-ships-transit-the-strait-of-hormuz-on-any-day-in-march",
                "title": "Direct transit distribution",
                "tier": "tier_1_direct_current",
                "role": "direct_traffic_distribution",
                "markets": [
                    {"market_ref": "1", "label": "Below 10 ships", "prob_yes": 0.20},
                    {"market_ref": "2", "label": "10 to 20 ships", "prob_yes": 0.60},
                    {"market_ref": "3", "label": "Above 20 ships", "prob_yes": 0.20}
                ],
                "fetch_error": None
            }
        ],
        "kalshi": [
            {
                "source": "kalshi",
                "event_ticker": "KXWTI-26MAR31",
                "title": "WTI thresholds",
                "tier": "tier_2_commodity_proxy",
                "role": "wti_thresholds",
                "markets": [
                    {"market_ref": "A", "label": "Below 65", "prob_yes": 0.25},
                    {"market_ref": "B", "label": "Above 75", "prob_yes": 0.35}
                ],
                "fetch_error": None
            }
        ],
        "gdelt": [
            {
                "source": "gdelt",
                "id": "hormuz_core",
                "role": "core_topic_news",
                "query": "\"Hormuz Strait\"",
                "article_count": 2,
                "articles": [
                    {"title": "Shipping risk rises", "url": "https://example.com/a", "domain": "example.com", "seendate": "20260328T100000Z"},
                    {"title": "Oil traders watch Hormuz", "url": "https://example.com/b", "domain": "example.com", "seendate": "20260328T110000Z"}
                ],
                "fetch_error": None
            }
        ],
        "google_news": []
    }


def sample_context():
    return {
        "schema_version": "context_sources.v1",
        "topic_id": "hormuz_strait",
        "generated_at": "2026-03-28T12:00:00Z",
        "social_discourse": [
            {
                "id": "hormuz_discourse",
                "role": "platform_discourse",
                "platform": "reddit",
                "query": "Hormuz Strait",
                "post_count": 1,
                "posts": [{"created_at": "2026-03-28T09:00:00Z", "title": "Hormuz discussion"}],
                "fetch_error": None
            }
        ],
        "oil_prices": [
            {
                "ticker": "CL=F",
                "label": "wti_front_month",
                "role": "oil_spot_series",
                "rows": [
                    {"date": "2026-03-27T00:00:00Z", "open": 70.0, "high": 72.0, "low": 69.5, "close": 71.0, "volume": 1000},
                    {"date": "2026-03-28T00:00:00Z", "open": 71.0, "high": 73.0, "low": 70.5, "close": 72.5, "volume": 1200}
                ]
            },
            {
                "ticker": "BZ=F",
                "label": "brent_front_month",
                "role": "oil_spot_series",
                "rows": [
                    {"date": "2026-03-27T00:00:00Z", "open": 73.0, "high": 74.0, "low": 72.5, "close": 73.5, "volume": 900},
                    {"date": "2026-03-28T00:00:00Z", "open": 73.5, "high": 75.0, "low": 73.0, "close": 74.8, "volume": 950}
                ]
            }
        ]
    }


def test_report_input_matches_schema(tmp_path: Path):
    role_mapping = load_json(Path(__file__).resolve().parents[1] / "configs/role_mapping_public.json")
    signal_snapshot = build_signal_snapshot(sample_catalog(), role_mapping, None, sample_context())
    report_input = build_report_input(
        signal_snapshot,
        diagnostics={"market_timing_gap_hours": 6, "news_heat_delta_24h": 2.0},
    )
    schema = load_json(Path(__file__).resolve().parents[1] / "schemas/report_input.schema.json")
    validate(instance=report_input, schema=schema)


def test_html_render_uses_public_fields_only(tmp_path: Path):
    role_mapping = load_json(Path(__file__).resolve().parents[1] / "configs/role_mapping_public.json")
    signal_snapshot = build_signal_snapshot(sample_catalog(), role_mapping, None, sample_context())
    report_input = build_report_input(
        signal_snapshot,
        diagnostics={"market_timing_gap_hours": 4, "news_heat_delta_24h": 1.0},
    )
    root = Path(__file__).resolve().parents[1]
    env = Environment(
        loader=FileSystemLoader(str(root / "templates")),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("hormuz_brief_report_simple.html.j2")
    html = template.render(**build_context(report_input))
    assert "MARKET VS PUBLIC SIGNALS" in html
    assert "private user layer" in html
    assert "Market vs User" not in html
