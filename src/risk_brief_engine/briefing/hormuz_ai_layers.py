#!/usr/bin/env python3
"""
Optional AI-assisted layers for the public-only briefing pipeline.

The OpenAI path is optional. If no API key is available, the module uses
deterministic local summaries so the pipeline remains fully runnable.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Iterable, List, Optional
from urllib import error as urlerror
from urllib import request as urlrequest


OPENAI_DEFAULT_MODEL = os.getenv("HORMUZ_AI_MODEL", "gpt-4.1-mini")
OPENAI_DEFAULT_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")


def pct_points(value: Optional[float], digits: int = 1) -> Optional[float]:
    if value is None:
        return None
    return round(value * 100, digits)


def build_metric_definitions() -> List[Dict[str, str]]:
    return [
        {"key": "market_prob_direct_hormuz", "label": "Direct Market Normal Probability", "units": "probability"},
        {"key": "market_prob_direct_hormuz_delta_24h", "label": "24h Market Momentum", "units": "points"},
        {"key": "news_intensity_delta_24h", "label": "News Heat", "units": "articles"},
        {"key": "market_timing_gap_hours", "label": "Market Timing Gap", "units": "hours"},
    ]


def build_market_contract_rows(signal_snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for family in signal_snapshot.get("market_signals") or []:
        for observation in family.get("observations") or []:
            rows.append(
                {
                    "source": family.get("source"),
                    "family_ref": family.get("family_ref"),
                    "role": family.get("role"),
                    "label": observation.get("label"),
                    "market_ref": observation.get("market_ref"),
                    "prob_yes": observation.get("prob_yes"),
                }
            )
    return rows[:80]


def build_news_headlines(signal_snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for family in signal_snapshot.get("news_signals") or []:
        for article in family.get("observations") or []:
            rows.append(
                {
                    "source": family.get("source"),
                    "family_ref": family.get("family_ref"),
                    "role": family.get("role"),
                    "title": article.get("title"),
                    "url": article.get("url"),
                    "domain": article.get("domain") or article.get("publisher"),
                    "published_at": article.get("published_at") or article.get("seendate") or article.get("pubDate"),
                }
            )
    return rows[:80]


def fallback_signal_detection(report_summary: Dict[str, Any], diagnostics: Dict[str, Any]) -> Dict[str, Any]:
    signals = []
    if report_summary.get("market_prob_direct_hormuz_delta_24h") is not None:
        signals.append(
            {
                "id": "market_prob_change",
                "label": "24h Market Momentum",
                "summary": f"Direct market moved {pct_points(report_summary['market_prob_direct_hormuz_delta_24h']):+.1f} pts over 24h.",
                "value": pct_points(report_summary["market_prob_direct_hormuz_delta_24h"]),
            }
        )
    if report_summary.get("news_intensity_delta_24h") is not None:
        signals.append(
            {
                "id": "news_spike",
                "label": "News Heat",
                "summary": f"News intensity changed by {report_summary['news_intensity_delta_24h']:+.1f} articles over 24h.",
                "value": report_summary["news_intensity_delta_24h"],
            }
        )
    if report_summary.get("market_timing_gap_hours") is not None:
        signals.append(
            {
                "id": "market_timing_gap",
                "label": "Market Timing Gap",
                "summary": f"Public news led direct market repricing by about {report_summary['market_timing_gap_hours']} hours.",
                "value": report_summary["market_timing_gap_hours"],
            }
        )
    if diagnostics.get("ranked_ok_drivers"):
        signals.append(
            {
                "id": "driver_alignment",
                "label": "Driver Alignment",
                "summary": "Diagnostics highlight news, oil, and social flow as the main public timing references.",
                "value": None,
            }
        )
    return {"signals": signals}


def fallback_evidence_map(market_rows: List[Dict[str, Any]], news_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "claims": [
            {
                "claim": "Direct market price is the canonical public target.",
                "evidence": market_rows[:5],
            },
            {
                "claim": "Public news flow is used as the primary narrative timing layer.",
                "evidence": news_rows[:5],
            },
        ]
    }


def maybe_openai_json(system_prompt: str, payload: Dict[str, Any], *, model: Optional[str] = None) -> Optional[Dict[str, Any]]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None
    body = {
        "model": model or OPENAI_DEFAULT_MODEL,
        "input": [
            {"role": "system", "content": [{"type": "input_text", "text": system_prompt}]},
            {"role": "user", "content": [{"type": "input_text", "text": json.dumps(payload, ensure_ascii=False)}]},
        ],
    }
    request = urlrequest.Request(
        f"{OPENAI_DEFAULT_BASE_URL.rstrip('/')}/responses",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlrequest.urlopen(request, timeout=60) as response:
            parsed = json.loads(response.read().decode("utf-8"))
    except (urlerror.URLError, json.JSONDecodeError, TimeoutError):
        return None
    for item in parsed.get("output", []):
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                try:
                    return json.loads(content["text"])
                except json.JSONDecodeError:
                    return None
    return None


def build_ai_layers(
    signal_snapshot: Dict[str, Any],
    report_summary: Dict[str, Any],
    *,
    diagnostics: Optional[Dict[str, Any]] = None,
    ai_model: Optional[str] = None,
) -> Dict[str, Any]:
    diagnostics = diagnostics or {}
    market_rows = build_market_contract_rows(signal_snapshot)
    news_rows = build_news_headlines(signal_snapshot)
    signal_detection = fallback_signal_detection(report_summary, diagnostics)
    evidence_map = fallback_evidence_map(market_rows, news_rows)

    ai_payload = {
        "summary": report_summary,
        "diagnostics": diagnostics,
        "market_rows": market_rows[:20],
        "news_rows": news_rows[:20],
    }
    ai_result = maybe_openai_json(
        "Return compact JSON with keys signal_detection and evidence_map. Be conservative and evidence-based.",
        ai_payload,
        model=ai_model,
    )
    if isinstance(ai_result, dict):
        signal_detection = ai_result.get("signal_detection") or signal_detection
        evidence_map = ai_result.get("evidence_map") or evidence_map

    return {
        "raw_info": {
            "market_rows": market_rows,
            "news_rows": news_rows,
        },
        "signal_detection": signal_detection,
        "evidence_map": evidence_map,
        "market_contract_rows": market_rows,
        "news_headlines": news_rows,
    }
