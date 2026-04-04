#!/usr/bin/env python3
"""
Build the public-only signal snapshot and report input objects.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import re
from collections import Counter
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .common import load_json, load_optional_json, project_root, write_json
from .hormuz_ai_layers import build_ai_layers, build_metric_definitions


def normalize_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def midpoint(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None and b is None:
        return None
    if a is None:
        return b
    if b is None:
        return a
    return (a + b) / 2.0


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def label_risk(score: Optional[float]) -> Optional[str]:
    if score is None:
        return None
    if score < 0.33:
        return "low"
    if score < 0.66:
        return "moderate"
    return "high"


def label_confidence(score: Optional[float]) -> Optional[str]:
    if score is None:
        return None
    if score < 0.4:
        return "low"
    if score < 0.7:
        return "medium"
    return "high"


def extract_numbers(text: str) -> List[float]:
    values: List[float] = []
    for match in re.findall(r"\d+(?:\.\d+)?", text):
        parsed = normalize_float(match)
        if parsed is not None:
            values.append(parsed)
    return values


def parse_threshold_value(text: str) -> Optional[float]:
    numbers = extract_numbers(text)
    return numbers[0] if numbers else None


def parse_range_bounds(text: str) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    lowered = text.lower()
    numbers = extract_numbers(text)
    lower = upper = midpoint_value = None
    if " to " in lowered and len(numbers) >= 2:
        lower, upper = numbers[0], numbers[1]
        midpoint_value = (lower + upper) / 2.0
    elif "below" in lowered and numbers:
        upper = numbers[0]
        midpoint_value = upper - 0.5
    elif "above" in lowered and numbers:
        lower = numbers[0]
        midpoint_value = lower + 0.5
    return lower, upper, midpoint_value


def parse_date_value(text: str) -> Optional[str]:
    cleaned = text.replace("Before ", "").replace("before ", "").strip()
    formats = ("%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y")
    for pattern in (r"([A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})", r"([A-Za-z]{3,9}\s+\d{1,2}\s+\d{4})"):
        match = re.search(pattern, cleaned)
        if match:
            cleaned = match.group(1)
            break
    for fmt in formats:
        try:
            return dt.datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_gdelt_seendate(value: Optional[str]) -> Optional[dt.datetime]:
    if not value:
        return None
    try:
        return dt.datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def parse_news_article_timestamp(article: Dict[str, Any]) -> Optional[dt.datetime]:
    if article.get("seendate"):
        return parse_gdelt_seendate(article.get("seendate"))
    for key in ("published_at", "publishedAt"):
        value = article.get(key)
        if value:
            try:
                return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
            except ValueError:
                continue
    if article.get("pubDate"):
        try:
            return parsedate_to_datetime(article["pubDate"]).astimezone(dt.timezone.utc)
        except Exception:
            return None
    return None


def history_path_for_observation(source: str, family_ref: str, market_ref: str, history_root: Path) -> Optional[Path]:
    if source == "polymarket":
        return history_root / "polymarket" / family_ref / f"{market_ref}.csv"
    if source == "kalshi":
        return history_root / "kalshi" / family_ref / f"{market_ref}.csv"
    return None


def compute_history_delta(csv_path: Path, *, price_column: str) -> Dict[str, Any]:
    if not csv_path.exists():
        return {"available": False}
    rows: List[Tuple[int, float]] = []
    with csv_path.open(encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            ts = row.get("ts")
            price = normalize_float(row.get(price_column))
            if ts is None or price is None:
                continue
            rows.append((int(ts), price))
    if len(rows) < 2:
        return {"available": False}
    rows.sort(key=lambda item: item[0])
    last_ts, last_price = rows[-1]
    reference = rows[0]
    cutoff = last_ts - 86400
    for row in rows:
        if row[0] >= cutoff:
            reference = row
            break
    return {
        "available": True,
        "last_ts": last_ts,
        "last_price": last_price,
        "reference_ts": reference[0],
        "reference_price": reference[1],
        "delta_24h": last_price - reference[1],
    }


def infer_threshold_ladder(observations: List[Dict[str, Any]], risk_polarity: str) -> Dict[str, Any]:
    rows = [obs for obs in observations if obs.get("threshold_value") is not None and obs.get("prob_yes") is not None]
    rows.sort(key=lambda row: row["threshold_value"])
    if not rows:
        return {"estimate": None, "risk_score": None}
    thresholds = [row["threshold_value"] for row in rows]
    probs = [row["prob_yes"] for row in rows]
    if len(thresholds) >= 2:
        total_prob = sum(max(prob, 0.0) for prob in probs)
        weighted_estimate = (
            sum(threshold * max(prob, 0.0) for threshold, prob in zip(thresholds, probs)) / total_prob
            if total_prob
            else thresholds[0]
        )
        ratio = (weighted_estimate - thresholds[0]) / (thresholds[-1] - thresholds[0])
    else:
        weighted_estimate = thresholds[0]
        ratio = probs[0]
    risk_score = 1.0 - ratio if risk_polarity == "down" else ratio
    return {"estimate": weighted_estimate, "risk_score": clamp(risk_score, 0.0, 1.0)}


def infer_range_distribution(observations: List[Dict[str, Any]], risk_polarity: str) -> Dict[str, Any]:
    rows = [obs for obs in observations if obs.get("range_midpoint") is not None and obs.get("prob_yes") is not None]
    if not rows:
        return {"estimate": None, "risk_score": None}
    total_prob = sum(max(obs["prob_yes"], 0.0) for obs in rows)
    estimate = (
        sum(obs["range_midpoint"] * obs["prob_yes"] for obs in rows) / total_prob
        if total_prob > 0
        else rows[0]["range_midpoint"]
    )
    midpoints = [obs["range_midpoint"] for obs in rows]
    min_value, max_value = min(midpoints), max(midpoints)
    ratio = 0.5 if math.isclose(min_value, max_value) else (estimate - min_value) / (max_value - min_value)
    risk_score = 1.0 - ratio if risk_polarity == "down" else ratio
    return {"estimate": estimate, "risk_score": clamp(risk_score, 0.0, 1.0)}


def infer_timing_ladder(observations: List[Dict[str, Any]], risk_polarity: str) -> Dict[str, Any]:
    rows = [obs for obs in observations if obs.get("date_value") and obs.get("prob_yes") is not None]
    rows.sort(key=lambda row: row["date_value"])
    if not rows:
        return {"estimate": None, "risk_score": None}
    probs = [row["prob_yes"] for row in rows]
    index = max(range(len(rows)), key=lambda idx: probs[idx])
    ratio = index / max(1, len(rows) - 1)
    risk_score = ratio if risk_polarity == "down" else 1.0 - ratio
    return {"estimate": rows[index]["date_value"], "risk_score": clamp(risk_score, 0.0, 1.0)}


def infer_binary_family(observations: List[Dict[str, Any]], risk_polarity: str) -> Dict[str, Any]:
    rows = [obs for obs in observations if obs.get("prob_yes") is not None]
    if not rows:
        return {"estimate": None, "risk_score": None}
    weighted_total = 0.0
    weight_sum = 0.0
    for row in rows:
        weight = row.get("weight") or 1.0
        weighted_total += row["prob_yes"] * weight
        weight_sum += weight
    estimate = weighted_total / weight_sum if weight_sum else rows[0]["prob_yes"]
    risk_score = 1.0 - estimate if risk_polarity == "down" else estimate
    return {"estimate": estimate, "risk_score": clamp(risk_score, 0.0, 1.0)}


def summarize_momentum(observations: List[Dict[str, Any]]) -> Dict[str, Any]:
    deltas = [obs["momentum"]["delta_24h"] for obs in observations if obs.get("momentum", {}).get("available")]
    if not deltas:
        return {"available": False, "delta_24h_average": None, "direction": "flat"}
    average_delta = sum(deltas) / len(deltas)
    return {
        "available": True,
        "delta_24h_average": average_delta,
        "direction": "up" if average_delta > 0 else "down" if average_delta < 0 else "flat",
    }


def infer_family_state(family_type: str, risk_polarity: str, observations: List[Dict[str, Any]]) -> Dict[str, Any]:
    if family_type == "threshold_ladder":
        return infer_threshold_ladder(observations, risk_polarity)
    if family_type == "range_distribution":
        return infer_range_distribution(observations, risk_polarity)
    if family_type == "timing_ladder":
        return infer_timing_ladder(observations, risk_polarity)
    return infer_binary_family(observations, risk_polarity)


def price_column_for_source(source: str) -> str:
    return "price" if source == "polymarket" else "price_close"


def build_market_observations(source: str, item: Dict[str, Any], history_root: Optional[Path]) -> List[Dict[str, Any]]:
    observations: List[Dict[str, Any]] = []
    for market in item.get("markets", []):
        label = market.get("label") or market.get("question") or ""
        prob_yes = normalize_float(market.get("prob_yes"))
        delta = None
        if history_root is not None:
            history_path = history_path_for_observation(source, item.get("slug") or item.get("event_ticker"), str(market.get("market_ref")), history_root)
            if history_path is not None:
                delta_info = compute_history_delta(history_path, price_column=price_column_for_source(source))
                if delta_info.get("available"):
                    delta = delta_info["delta_24h"]
        lower, upper, midpoint_value = parse_range_bounds(label)
        observations.append(
            {
                "market_ref": str(market.get("market_ref")),
                "label": label,
                "prob_yes": prob_yes,
                "weight": 1.0,
                "threshold_value": parse_threshold_value(label),
                "range_low": lower,
                "range_high": upper,
                "range_midpoint": midpoint_value,
                "date_value": parse_date_value(label),
                "momentum": {"available": delta is not None, "delta_24h": delta},
            }
        )
    return observations


def summarize_market_family(source: str, item: Dict[str, Any], mapping: Dict[str, Any], history_root: Optional[Path]) -> Dict[str, Any]:
    family_ref = item.get("slug") or item.get("event_ticker")
    observations = build_market_observations(source, item, history_root)
    state = infer_family_state(mapping["family_type"], mapping["risk_polarity"], observations)
    momentum = summarize_momentum(observations)
    risk_score = state.get("risk_score")
    return {
        "family_id": f"{source}:{family_ref}",
        "source": source,
        "family_ref": family_ref,
        "role": item["role"],
        "signal_group": mapping["signal_group"],
        "family_type": mapping["family_type"],
        "metric_name": mapping["metric_name"],
        "units": mapping["units"],
        "risk_polarity": mapping["risk_polarity"],
        "report_bucket": mapping["report_bucket"],
        "scoring_weight": mapping.get("scoring_weight", 1.0),
        "tier": item.get("tier"),
        "title": item.get("title"),
        "market_count": len(item.get("markets") or []),
        "fetch_error": item.get("fetch_error"),
        "success": item.get("fetch_error") is None and bool(observations),
        "risk_score": risk_score,
        "normal_prob": None if risk_score is None else clamp(1.0 - float(risk_score), 0.0, 1.0),
        "observations": observations,
        "momentum": momentum,
    }


def summarize_news_family(source: str, item: Dict[str, Any], mapping: Dict[str, Any]) -> Dict[str, Any]:
    articles = item.get("articles") or []
    domains = Counter(article.get("domain") or article.get("publisher") for article in articles if article.get("domain") or article.get("publisher"))
    article_count = int(item.get("article_count", len(articles)))
    latest_seen = None
    for article in articles:
        parsed = parse_news_article_timestamp(article)
        if parsed is None:
            continue
        iso = parsed.isoformat()
        latest_seen = iso if latest_seen is None or iso > latest_seen else latest_seen
    base_score = clamp(article_count / 8.0, 0.0, 1.0)
    risk_score = 1.0 - base_score if mapping["risk_polarity"] == "down" else base_score
    return {
        "family_id": f"{source}:{item['id']}",
        "source": source,
        "family_ref": item["id"],
        "role": item["role"],
        "signal_group": mapping["signal_group"],
        "family_type": mapping["family_type"],
        "metric_name": mapping["metric_name"],
        "units": mapping["units"],
        "risk_polarity": mapping["risk_polarity"],
        "report_bucket": mapping["report_bucket"],
        "scoring_weight": mapping.get("scoring_weight", 1.0),
        "tier": "narrative",
        "title": item["id"],
        "market_count": 0,
        "fetch_error": item.get("fetch_error"),
        "success": item.get("fetch_error") is None,
        "risk_score": risk_score,
        "normal_prob": None if risk_score is None else clamp(1.0 - float(risk_score), 0.0, 1.0),
        "implied_state": {
            "article_count": article_count,
            "latest_seen": latest_seen,
            "top_domains": domains.most_common(5),
        },
        "observations": articles,
        "momentum": {"available": False, "delta_24h_average": None, "direction": "flat"},
    }


def aggregate_families(families: List[Dict[str, Any]]) -> Dict[str, Any]:
    valid = [family for family in families if family.get("normal_prob") is not None]
    if not valid:
        return {"aggregate_normal_prob": None, "aggregate_risk_prob": None, "families": []}
    weighted_total = 0.0
    weight_sum = 0.0
    for family in valid:
        weight = family.get("scoring_weight", 1.0)
        weighted_total += family["normal_prob"] * weight
        weight_sum += weight
    aggregate_normal = weighted_total / weight_sum if weight_sum else valid[0]["normal_prob"]
    return {
        "aggregate_normal_prob": aggregate_normal,
        "aggregate_risk_prob": clamp(1.0 - aggregate_normal, 0.0, 1.0),
        "families": [
            {
                "family_id": family["family_id"],
                "source": family["source"],
                "family_ref": family["family_ref"],
                "title": family.get("title"),
                "role": family["role"],
                "normal_prob": family.get("normal_prob"),
                "risk_score": family.get("risk_score"),
                "momentum": family.get("momentum"),
            }
            for family in valid
        ],
    }


def summarize_context_sources(context_sources: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not context_sources:
        return {
            "social_discourse": {"post_count": 0},
            "oil_prices": {"wti_close": None, "wti_change_24h": None, "brent_close": None, "brent_change_24h": None},
        }
    social_results = context_sources.get("social_discourse") or []
    social_post_count = sum(int(item.get("post_count", 0)) for item in social_results)
    oil_rows = {item.get("label"): item.get("rows") or [] for item in context_sources.get("oil_prices") or []}

    def latest_change(rows: List[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float]]:
        if not rows:
            return None, None
        values = [(row.get("date"), normalize_float(row.get("close"))) for row in rows]
        values = [(date, close) for date, close in values if date and close is not None]
        if not values:
            return None, None
        last_close = values[-1][1]
        ref_close = values[-2][1] if len(values) >= 2 else values[0][1]
        return last_close, None if ref_close is None else last_close - ref_close

    wti_close, wti_change = latest_change(oil_rows.get("wti_front_month", []))
    brent_close, brent_change = latest_change(oil_rows.get("brent_front_month", []))
    return {
        "social_discourse": {"post_count": social_post_count, "queries": social_results},
        "oil_prices": {
            "wti_close": wti_close,
            "wti_change_24h": wti_change,
            "brent_close": brent_close,
            "brent_change_24h": brent_change,
            "series": context_sources.get("oil_prices") or [],
        },
    }


def build_signal_snapshot(
    source_catalog: Dict[str, Any],
    role_mapping: Dict[str, Any],
    history_root: Optional[Path],
    context_sources: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    role_defs = role_mapping["roles"]
    market_families: List[Dict[str, Any]] = []
    for item in source_catalog.get("polymarket", []):
        mapping = role_defs.get(item.get("role"))
        if mapping:
            market_families.append(summarize_market_family("polymarket", item, mapping, history_root))
    for item in source_catalog.get("kalshi", []):
        mapping = role_defs.get(item.get("role"))
        if mapping:
            market_families.append(summarize_market_family("kalshi", item, mapping, history_root))

    news_families: List[Dict[str, Any]] = []
    for source in ("gdelt", "google_news"):
        for item in source_catalog.get(source, []):
            mapping = role_defs.get(item.get("role"))
            if mapping:
                news_families.append(summarize_news_family(source, item, mapping))

    direct_families = [family for family in market_families if family.get("report_bucket") == "market_direct"]
    composite_families = [family for family in market_families if family.get("report_bucket") == "market_proxy"]
    market_summary = {
        "direct_hormuz": aggregate_families(direct_families),
        "composite_risk": aggregate_families(composite_families),
    }

    total_articles = sum(family.get("implied_state", {}).get("article_count", 0) for family in news_families)
    news_summary = {
        "article_count": total_articles,
        "families": [
            {
                "family_id": family["family_id"],
                "source": family["source"],
                "role": family["role"],
                "article_count": family.get("implied_state", {}).get("article_count", 0),
            }
            for family in news_families
        ],
    }

    context_summary = summarize_context_sources(context_sources)
    direct_risk = market_summary["direct_hormuz"].get("aggregate_risk_prob")
    composite_risk = market_summary["composite_risk"].get("aggregate_risk_prob")
    news_risk = clamp(total_articles / 24.0, 0.0, 1.0)
    parts = [value for value in (direct_risk, composite_risk, news_risk) if value is not None]
    overall_score = sum(parts) / len(parts) if parts else None

    return {
        "schema_version": "signal_snapshot.v1",
        "snapshot_id": f"sig_{source_catalog['topic_id']}_{source_catalog['as_of_date'].replace('-', '')}",
        "topic_id": source_catalog["topic_id"],
        "as_of": source_catalog.get("generated_at"),
        "family_signals": market_families + news_families,
        "market_signals": market_families,
        "news_signals": news_families,
        "context_sources": context_sources or {},
        "source_coverage": {
            "successful_market_family_count": sum(1 for family in market_families if family.get("success")),
            "successful_news_family_count": sum(1 for family in news_families if family.get("success")),
        },
        "derived_signals": {
            "market_summary": market_summary,
            "news_summary": news_summary,
            "context_summary": context_summary,
            "overall": {
                "overall_risk_score": overall_score,
                "overall_risk_level": label_risk(overall_score),
                "confidence": label_confidence(0.8 if direct_risk is not None else 0.5),
            },
        },
    }


def build_scenarios(report_summary: Dict[str, Any]) -> List[Dict[str, Any]]:
    direct_normal = report_summary.get("market_prob_direct_hormuz") or 0.5
    news_heat = report_summary.get("news_intensity_delta_24h") or 0.0
    scenario_b = clamp((1.0 - direct_normal) * 0.55 + news_heat * 0.15 + 0.20, 0.10, 0.45)
    scenario_c = clamp((1.0 - direct_normal) * 0.30 + news_heat * 0.10, 0.05, 0.30)
    scenario_a = clamp(1.0 - scenario_b - scenario_c, 0.35, 0.80)
    total = scenario_a + scenario_b + scenario_c
    scenario_a, scenario_b, scenario_c = (scenario_a / total, scenario_b / total, scenario_c / total)
    return [
        {
            "id": "A",
            "name": "Normal",
            "probability": scenario_a,
            "confidence": "medium" if scenario_a > 0.45 else "low",
            "implication": "Transit remains open, but risk monitoring still matters because proxy markets remain elevated.",
        },
        {
            "id": "B",
            "name": "Partial Disruption",
            "probability": scenario_b,
            "confidence": "medium",
            "implication": "Shipping friction, insurance repricing, and crude volatility remain the base public-market stress case.",
        },
        {
            "id": "C",
            "name": "Blockade / Major Escalation",
            "probability": scenario_c,
            "confidence": "low" if scenario_c < 0.18 else "medium",
            "implication": "A rapid closure or military escalation would widen the move across oil, freight, and insurance proxies.",
        },
    ]


def build_report_input(signal_snapshot: Dict[str, Any], diagnostics: Optional[Dict[str, Any]] = None, *, ai_model: Optional[str] = None) -> Dict[str, Any]:
    diagnostics = diagnostics or {}
    overall = signal_snapshot["derived_signals"]["overall"]
    market_summary = signal_snapshot["derived_signals"]["market_summary"]
    news_summary = signal_snapshot["derived_signals"]["news_summary"]
    context_summary = signal_snapshot["derived_signals"]["context_summary"]
    direct_market = market_summary["direct_hormuz"]
    composite_market = market_summary["composite_risk"]

    direct_normal = direct_market.get("aggregate_normal_prob")
    direct_delta = None
    if direct_market.get("families"):
        deltas = [
            family.get("momentum", {}).get("delta_24h_average")
            for family in direct_market["families"]
            if family.get("momentum", {}).get("available")
        ]
        if deltas:
            direct_delta = sum(deltas) / len(deltas)
    news_heat_delta = diagnostics.get("news_heat_delta_24h")
    market_timing_gap = diagnostics.get("market_timing_gap_hours")
    oil_change = context_summary.get("oil_prices", {}).get("wti_change_24h")
    report_summary = {
        "headline": "Hormuz Strait public market and news snapshot",
        "canonical_target": "P(Normal Transit | next 7 days)",
        "canonical_target_key": "normal_transit_next_7d",
        "target_horizon_days": 7,
        "risk_level": overall["overall_risk_level"],
        "risk_score": overall["overall_risk_score"],
        "confidence": overall["confidence"],
        "momentum_direction": "up" if (direct_delta or 0.0) < 0 else "down" if (direct_delta or 0.0) > 0 else "flat",
        "market_prob_direct_hormuz": direct_normal,
        "market_prob_direct_hormuz_delta_24h": direct_delta,
        "market_prob_composite_risk": composite_market.get("aggregate_risk_prob"),
        "market_prob_composite_risk_delta_24h": None,
        "market_prob_normal": direct_normal,
        "market_prob_delta_24h": direct_delta,
        "news_intensity_delta_24h": news_heat_delta,
        "market_timing_gap_hours": market_timing_gap,
        "coverage_note": (
            f"{signal_snapshot['source_coverage']['successful_market_family_count']} market families and "
            f"{signal_snapshot['source_coverage']['successful_news_family_count']} news bundles were ingested."
        ),
    }

    ai_layers = build_ai_layers(
        signal_snapshot,
        report_summary,
        diagnostics=diagnostics,
        ai_model=ai_model,
    )
    scenarios = build_scenarios(report_summary)

    return {
        "schema_version": "report_input.v1",
        "report_input_id": f"rpt_{signal_snapshot['snapshot_id']}",
        "topic_id": signal_snapshot["topic_id"],
        "snapshot_id": signal_snapshot["snapshot_id"],
        "as_of": signal_snapshot["as_of"],
        "metric_definitions": build_metric_definitions(),
        "summary": report_summary,
        "signals": {
            "target_definition": {
                "canonical_target": "P(Normal Transit | next 7 days)",
                "canonical_target_key": "normal_transit_next_7d",
                "target_horizon_days": 7,
                "primary_market_reference": "direct_hormuz",
            },
            "market": market_summary,
            "news": news_summary,
            "context": context_summary,
            "signal_alignment": {
                "direct_market": direct_market.get("aggregate_normal_prob"),
                "composite_market": composite_market.get("aggregate_risk_prob"),
                "news_spike": news_heat_delta,
                "oil_proxy_move": oil_change,
                "timing_gap": market_timing_gap,
            },
        },
        "scenario_inputs": {
            "scenario_set": scenarios,
            "primary_focus": max(scenarios, key=lambda item: item["probability"])["id"],
        },
        "evidence": {
            "market_families": signal_snapshot["market_signals"],
            "news_queries": signal_snapshot["news_signals"],
            "market_contract_rows": ai_layers.get("market_contract_rows", []),
            "news_headlines": ai_layers.get("news_headlines", []),
            "social_discourse": context_summary.get("social_discourse", {}).get("queries", []),
            "oil_prices": context_summary.get("oil_prices", {}).get("series", []),
            "data_gaps": [
                family["family_id"]
                for family in signal_snapshot["family_signals"]
                if family.get("fetch_error")
            ],
        },
        "ai_layers": ai_layers,
        "rendering_hints": {
            "page_1": {
                "title": "HORMUZ STRAIT RISK BRIEF",
                "subtitle": "Market vs Public Signals",
            },
            "page_2": {
                "title": "MARKET VS PUBLIC SIGNALS",
                "lead_statement": "Public markets, news flow, and oil proxies should be read together rather than in isolation.",
            },
        },
    }


def parse_args() -> argparse.Namespace:
    root = project_root()
    parser = argparse.ArgumentParser(description="Build the public-only signal snapshot and report input.")
    parser.add_argument("--catalog", type=Path, default=root / "data/source_catalog/source_catalog.json")
    parser.add_argument("--role-mapping", type=Path, default=root / "configs/role_mapping_public.json")
    parser.add_argument("--history-root", type=Path, default=root / "data/backfill")
    parser.add_argument("--context-sources", type=Path, default=root / "data/context/context_sources.json")
    parser.add_argument("--diagnostics", type=Path, default=root / "data/diagnostics/lead_lag_summary.json")
    parser.add_argument("--signal-output", type=Path, default=root / "data/report/signal_snapshot.json")
    parser.add_argument("--report-output", type=Path, default=root / "data/report/report_input.json")
    parser.add_argument("--ai-model", default=None, help="Optional OpenAI model name.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    history_root = args.history_root if args.history_root.exists() else None
    source_catalog = load_json(args.catalog)
    role_mapping = load_json(args.role_mapping)
    context_sources = load_optional_json(args.context_sources)
    diagnostics = load_optional_json(args.diagnostics)
    signal_snapshot = build_signal_snapshot(source_catalog, role_mapping, history_root, context_sources)
    report_input = build_report_input(signal_snapshot, diagnostics, ai_model=args.ai_model)
    write_json(args.signal_output, signal_snapshot)
    write_json(args.report_output, report_input)
    print(f"Wrote signal snapshot to {args.signal_output}")
    print(f"Wrote report input to {args.report_output}")


if __name__ == "__main__":
    main()
