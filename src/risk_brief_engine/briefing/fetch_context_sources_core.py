#!/usr/bin/env python3
"""
Fetch public context sources used by the briefing pipeline.

This module keeps only public context families:
- Reddit
- Hacker News
- oil-linked Yahoo Finance series
"""

from __future__ import annotations

import argparse
import datetime as dt
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from ..data_sources.yfinance import build_price_table
from .common import load_json, project_root, write_json


def http_get_json(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    timeout: int = 30,
    retry_delays: Optional[List[float]] = None,
) -> Any:
    retry_delays = retry_delays or [2.0, 5.0, 10.0]
    headers = {"User-Agent": "commodity-risk-brief-engine/0.1", "Accept": "application/json"}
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


def iso_from_unix(ts: Any) -> Optional[str]:
    try:
        return dt.datetime.fromtimestamp(float(ts), tz=dt.timezone.utc).isoformat()
    except Exception:
        return None


def fetch_reddit_bundle(base_url: str, limit: int, item: Dict[str, Any]) -> Dict[str, Any]:
    payload = http_get_json(
        base_url,
        params={"q": item["query"], "limit": limit, "sort": "new", "t": "month"},
    )
    children = ((payload or {}).get("data") or {}).get("children") or []
    posts = []
    for child in children:
        data = child.get("data") or {}
        permalink = data.get("permalink")
        posts.append(
            {
                "platform": "reddit",
                "id": data.get("id"),
                "title": data.get("title"),
                "subreddit": data.get("subreddit"),
                "created_at": iso_from_unix(data.get("created_utc")),
                "score": data.get("score"),
                "num_comments": data.get("num_comments"),
                "url": f"https://www.reddit.com{permalink}" if permalink else data.get("url"),
                "domain": data.get("domain"),
            }
        )
    return {
        "id": item["id"],
        "role": item["role"],
        "platform": "reddit",
        "query": item["query"],
        "post_count": len(posts),
        "posts": posts,
        "fetch_error": None,
    }


def fetch_hn_bundle(base_url: str, hits_per_page: int, item: Dict[str, Any]) -> Dict[str, Any]:
    payload = http_get_json(
        base_url,
        params={"query": item["query"], "tags": "story", "hitsPerPage": hits_per_page},
    )
    posts = []
    for hit in (payload or {}).get("hits") or []:
        posts.append(
            {
                "platform": "hackernews",
                "id": hit.get("objectID"),
                "title": hit.get("title"),
                "author": hit.get("author"),
                "created_at": hit.get("created_at"),
                "points": hit.get("points"),
                "num_comments": hit.get("num_comments"),
                "url": hit.get("url"),
                "domain": (hit.get("url") or "").split("/")[2] if hit.get("url") else None,
            }
        )
    return {
        "id": item["id"],
        "role": item["role"],
        "platform": "hackernews",
        "query": item["query"],
        "post_count": len(posts),
        "posts": posts,
        "fetch_error": None,
    }


def fetch_social_discourse(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    social_cfg = config.get("social_discourse", {})
    reddit_cfg = social_cfg.get("reddit") or {}
    for item in reddit_cfg.get("queries", []):
        try:
            results.append(fetch_reddit_bundle(reddit_cfg["base_url"], int(reddit_cfg.get("limit", 8)), item))
            time.sleep(float(reddit_cfg.get("pause_seconds", 1.0)))
        except Exception as exc:
            results.append(
                {
                    "id": item["id"],
                    "role": item["role"],
                    "platform": "reddit",
                    "query": item["query"],
                    "post_count": 0,
                    "posts": [],
                    "fetch_error": str(exc),
                }
            )

    hn_cfg = social_cfg.get("hackernews") or {}
    for item in hn_cfg.get("queries", []):
        try:
            results.append(fetch_hn_bundle(hn_cfg["base_url"], int(hn_cfg.get("hits_per_page", 8)), item))
            time.sleep(float(hn_cfg.get("pause_seconds", 1.0)))
        except Exception as exc:
            results.append(
                {
                    "id": item["id"],
                    "role": item["role"],
                    "platform": "hackernews",
                    "query": item["query"],
                    "post_count": 0,
                    "posts": [],
                    "fetch_error": str(exc),
                }
            )
    return results


def fetch_oil_prices(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    oil_cfg = config.get("oil_prices") or {}
    ticker_map = {item["ticker"]: item["label"] for item in oil_cfg.get("tickers", [])}
    if not ticker_map:
        return []
    frame = build_price_table(
        ticker_map,
        start=oil_cfg.get("start"),
        end=oil_cfg.get("end"),
        interval=oil_cfg.get("interval", "1d"),
        dataset="equity",
    )
    results = []
    for ticker, label in ticker_map.items():
        subset = frame.loc[frame["ticker"] == ticker].copy()
        subset["date"] = subset["date"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        results.append(
            {
                "ticker": ticker,
                "label": label,
                "role": next((item["role"] for item in oil_cfg.get("tickers", []) if item["ticker"] == ticker), None),
                "rows": subset[["date", "open", "high", "low", "close", "volume"]].to_dict(orient="records"),
            }
        )
    return results


def parse_args() -> argparse.Namespace:
    root = project_root()
    parser = argparse.ArgumentParser(description="Fetch public context sources for the Hormuz brief.")
    parser.add_argument(
        "--config",
        type=Path,
        default=root / "configs/hormuz_public.json",
        help="Path to the public Hormuz config.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=root / "data/context/context_sources.json",
        help="Output path for the context source payload.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = load_json(args.config)
    payload = {
        "schema_version": "context_sources.v1",
        "topic_id": config["topic_id"],
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "social_discourse": fetch_social_discourse(config),
        "oil_prices": fetch_oil_prices(config),
    }
    write_json(args.output, payload)
    print(f"Wrote context sources to {args.output}")


if __name__ == "__main__":
    main()
