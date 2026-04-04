#!/usr/bin/env python3
"""
Fetch a public-only source catalog for the Hormuz risk brief.

This public build keeps only market metadata and public news sources:
- Polymarket
- Kalshi
- GDELT
- Google News RSS
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import quote_plus, urlparse
from xml.etree import ElementTree as ET

import requests

from .common import load_json, project_root, write_json

POLY_EVENTS_URL = "https://gamma-api.polymarket.com/events"


def http_get_json(
    url: str,
    *,
    params: Dict[str, Any] | None = None,
    timeout: int = 30,
    retry_delays: List[float] | None = None,
) -> Any:
    headers = {"User-Agent": "commodity-risk-brief-engine/0.1", "Accept": "application/json"}
    retry_delays = retry_delays or [2.0, 5.0, 10.0]
    last_error: Exception | None = None
    for attempt in range(len(retry_delays) + 1):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=timeout)
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            last_error = exc
            if attempt == len(retry_delays):
                raise
            time.sleep(retry_delays[attempt])
    raise RuntimeError(f"Failed to fetch {url}: {last_error}")


def http_get_text(
    url: str,
    *,
    params: Dict[str, Any] | None = None,
    timeout: int = 30,
    retry_delays: List[float] | None = None,
) -> str:
    headers = {"User-Agent": "commodity-risk-brief-engine/0.1", "Accept": "application/xml,text/xml"}
    retry_delays = retry_delays or [2.0, 5.0, 10.0]
    last_error: Exception | None = None
    for attempt in range(len(retry_delays) + 1):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=timeout)
            response.raise_for_status()
            return response.text
        except Exception as exc:
            last_error = exc
            if attempt == len(retry_delays):
                raise
            time.sleep(retry_delays[attempt])
    raise RuntimeError(f"Failed to fetch {url}: {last_error}")


def normalize_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def midpoint(a: float | None, b: float | None) -> float | None:
    if a is None and b is None:
        return None
    if a is None:
        return b
    if b is None:
        return a
    return (a + b) / 2.0


def parse_outcome_prices(raw: Any) -> list[float]:
    if isinstance(raw, list):
        values = [normalize_float(item) for item in raw]
        return [item for item in values if item is not None]
    if isinstance(raw, str):
        try:
            return parse_outcome_prices(json.loads(raw))
        except Exception:
            return []
    return []


def summarize_polymarket_event(item: Dict[str, Any]) -> Dict[str, Any]:
    payload = http_get_json(POLY_EVENTS_URL, params={"slug": item["slug"]})
    if not payload:
        return {
            "source": "polymarket",
            "slug": item["slug"],
            "role": item["role"],
            "tier": item["tier"],
            "fetch_error": "event_not_found",
            "markets": [],
        }

    event = payload[0]
    markets = []
    for market in event.get("markets") or []:
        clob_token_ids = market.get("clobTokenIds")
        if isinstance(clob_token_ids, str):
            try:
                clob_token_ids = json.loads(clob_token_ids)
            except Exception:
                clob_token_ids = []
        outcome_prices = parse_outcome_prices(market.get("outcomePrices"))
        prob_yes = outcome_prices[0] if outcome_prices else None
        markets.append(
            {
                "market_ref": str(market.get("id")),
                "label": market.get("question"),
                "question": market.get("question"),
                "slug": market.get("slug"),
                "condition_id": market.get("conditionId"),
                "yes_token_id": clob_token_ids[0] if isinstance(clob_token_ids, list) and clob_token_ids else None,
                "prob_yes": prob_yes,
                "active": bool(market.get("active")),
                "closed": bool(market.get("closed")),
                "volume": normalize_float(market.get("volume")),
                "liquidity": normalize_float(market.get("liquidity")),
                "end_date": market.get("endDate"),
            }
        )

    return {
        "source": "polymarket",
        "slug": event.get("slug"),
        "event_id": event.get("id"),
        "title": event.get("title"),
        "tier": item["tier"],
        "role": item["role"],
        "notes": item.get("notes"),
        "markets": markets,
        "volume": normalize_float(event.get("volume")),
        "liquidity": normalize_float(event.get("liquidity")),
        "end_date": event.get("endDate"),
        "fetch_error": None,
    }


def summarize_kalshi_event(base_url: str, item: Dict[str, Any]) -> Dict[str, Any]:
    payload = http_get_json(f"{base_url}/{item['event_ticker']}")
    event = payload.get("event") or {}
    markets = []
    for market in payload.get("markets") or []:
        last_price = normalize_float(market.get("last_price_dollars"))
        yes_bid = normalize_float(market.get("yes_bid_dollars"))
        yes_ask = normalize_float(market.get("yes_ask_dollars"))
        markets.append(
            {
                "market_ref": market.get("ticker"),
                "label": market.get("title"),
                "question": market.get("title"),
                "prob_yes": last_price if last_price is not None else midpoint(yes_bid, yes_ask),
                "yes_bid": yes_bid,
                "yes_ask": yes_ask,
                "status": market.get("status"),
                "result": market.get("result"),
                "volume": normalize_float(market.get("volume_fp")),
                "open_interest": normalize_float(market.get("open_interest_fp")),
                "close_time": market.get("close_time"),
            }
        )

    return {
        "source": "kalshi",
        "event_ticker": event.get("event_ticker") or item["event_ticker"],
        "series_ticker": event.get("series_ticker"),
        "title": event.get("title"),
        "tier": item["tier"],
        "role": item["role"],
        "notes": item.get("notes"),
        "markets": markets,
        "fetch_error": None,
    }


def summarize_gdelt_query(base_url: str, max_records: int, item: Dict[str, Any]) -> Dict[str, Any]:
    payload = http_get_json(
        base_url,
        params={
            "query": item["query"],
            "mode": "artlist",
            "format": "json",
            "maxrecords": str(max_records),
        },
        retry_delays=[5.0, 10.0, 20.0, 40.0],
    )
    articles = []
    for article in payload.get("articles") or []:
        url = article.get("url")
        articles.append(
            {
                "title": article.get("title"),
                "url": url,
                "domain": urlparse(url).netloc if url else None,
                "seendate": article.get("seendate"),
                "socialimage": article.get("socialimage"),
                "language": article.get("language"),
                "sourcecountry": article.get("sourcecountry"),
            }
        )
    return {
        "source": "gdelt",
        "id": item["id"],
        "role": item["role"],
        "query": item["query"],
        "article_count": len(articles),
        "articles": articles,
        "fetch_error": None,
    }


def summarize_google_news_query(base_url: str, item: Dict[str, Any], *, limit: int, hl: str, gl: str, ceid: str) -> Dict[str, Any]:
    query = quote_plus(item["query"])
    rss_text = http_get_text(
        f"{base_url}?q={query}&hl={hl}&gl={gl}&ceid={ceid}",
        retry_delays=[4.0, 8.0, 16.0],
    )
    root = ET.fromstring(rss_text)
    articles = []
    for node in root.findall("./channel/item")[:limit]:
        url = node.findtext("link")
        pub_date = node.findtext("pubDate")
        published_at = None
        if pub_date:
            try:
                published_at = parsedate_to_datetime(pub_date).astimezone(timezone.utc).isoformat()
            except Exception:
                published_at = None
        articles.append(
            {
                "title": node.findtext("title"),
                "url": url,
                "domain": urlparse(url).netloc if url else None,
                "publisher": node.findtext("source"),
                "pubDate": pub_date,
                "published_at": published_at,
            }
        )
    return {
        "source": "google_news",
        "id": item["id"],
        "role": item["role"],
        "query": item["query"],
        "article_count": len(articles),
        "articles": articles,
        "fetch_error": None,
    }


def build_catalog(config: Dict[str, Any]) -> Dict[str, Any]:
    polymarket = []
    for item in config.get("polymarket", {}).get("events", []):
        try:
            polymarket.append(summarize_polymarket_event(item))
        except Exception as exc:
            polymarket.append(
                {
                    "source": "polymarket",
                    "slug": item["slug"],
                    "role": item["role"],
                    "tier": item["tier"],
                    "markets": [],
                    "fetch_error": str(exc),
                }
            )

    kalshi = []
    base_url = config.get("kalshi", {}).get("base_url")
    for item in config.get("kalshi", {}).get("events", []):
        try:
            kalshi.append(summarize_kalshi_event(base_url, item))
        except Exception as exc:
            kalshi.append(
                {
                    "source": "kalshi",
                    "event_ticker": item["event_ticker"],
                    "role": item["role"],
                    "tier": item["tier"],
                    "markets": [],
                    "fetch_error": str(exc),
                }
            )

    gdelt_items = []
    gdelt_cfg = config.get("gdelt", {})
    for item in gdelt_cfg.get("queries", []):
        try:
            gdelt_items.append(summarize_gdelt_query(gdelt_cfg["base_url"], int(gdelt_cfg.get("max_records_per_query", 5)), item))
            time.sleep(float(gdelt_cfg.get("pause_seconds", 1.0)))
        except Exception as exc:
            gdelt_items.append(
                {
                    "source": "gdelt",
                    "id": item["id"],
                    "role": item["role"],
                    "query": item["query"],
                    "article_count": 0,
                    "articles": [],
                    "fetch_error": str(exc),
                }
            )

    google_news_items = []
    google_cfg = config.get("google_news", {})
    for item in google_cfg.get("queries", []):
        try:
            google_news_items.append(
                summarize_google_news_query(
                    google_cfg["base_url"],
                    item,
                    limit=int(google_cfg.get("limit", 8)),
                    hl=google_cfg.get("hl", "en-US"),
                    gl=google_cfg.get("gl", "US"),
                    ceid=google_cfg.get("ceid", "US:en"),
                )
            )
            time.sleep(float(google_cfg.get("pause_seconds", 1.0)))
        except Exception as exc:
            google_news_items.append(
                {
                    "source": "google_news",
                    "id": item["id"],
                    "role": item["role"],
                    "query": item["query"],
                    "article_count": 0,
                    "articles": [],
                    "fetch_error": str(exc),
                }
            )

    return {
        "schema_version": "source_catalog.v1",
        "topic_id": config["topic_id"],
        "as_of_date": config["as_of_date"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "polymarket": polymarket,
        "kalshi": kalshi,
        "gdelt": gdelt_items,
        "google_news": google_news_items,
        "metadata": {
            "config_name": config.get("name", "hormuz_public"),
            "public_only": True,
        },
    }


def parse_args() -> argparse.Namespace:
    root = project_root()
    parser = argparse.ArgumentParser(description="Fetch the public-only Hormuz source catalog.")
    parser.add_argument(
        "--config",
        type=Path,
        default=root / "configs/hormuz_public.json",
        help="Path to the public Hormuz config.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=root / "data/source_catalog/source_catalog.json",
        help="Output path for the source catalog JSON.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = load_json(args.config)
    payload = build_catalog(config)
    write_json(args.output, payload)
    print(f"Wrote source catalog to {args.output}")


if __name__ == "__main__":
    main()
