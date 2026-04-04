#!/usr/bin/env python3
"""
Backfill hourly market history for selected Hormuz source families.

Default scope:
- tier_1_direct_current
- tier_1_direct_historical
- tier_2_commodity_proxy

Outputs:
- data/hormuz/backfill/polymarket/<event_slug>/<market_id>.csv
- data/hormuz/backfill/kalshi/<event_ticker>/<ticker>.csv
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Sequence, Tuple

import requests

from .common import project_root, write_json

POLY_PRICE_URL = "https://clob.polymarket.com/prices-history"
KALSHI_CANDLE_URL_TEMPLATE = "https://api.elections.kalshi.com/trade-api/v2/series/{series}/markets/{ticker}/candlesticks"


def load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text())


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def parse_date(value: str, *, is_end: bool = False) -> dt.datetime:
    base = dt.datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    return base + dt.timedelta(days=1 if is_end else 0)


def utc_timestamp(value: dt.datetime) -> int:
    return int(value.timestamp())


def iter_windows(start_ts: int, end_ts: int, chunk_seconds: int) -> Iterator[Tuple[int, int]]:
    cursor = start_ts
    while cursor < end_ts:
        window_end = min(cursor + chunk_seconds, end_ts)
        yield cursor, window_end
        cursor = window_end


def http_get_json(url: str, *, params: Dict[str, Any], timeout: int = 30) -> Dict[str, Any]:
    headers = {"User-Agent": "hormuz-history-backfill/0.1", "Accept": "application/json"}
    retry_delays = [1.5, 3.0, 6.0]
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


def normalize_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def backfill_polymarket_family(
    item: Dict[str, Any],
    output_root: Path,
    start_ts: int,
    end_ts: int,
    fidelity_minutes: int,
    chunk_days: int,
    pause_seconds: float,
    skip_existing: bool,
) -> List[Dict[str, Any]]:
    family_dir = output_root / "polymarket" / item["slug"]
    ensure_dir(family_dir)
    chunk_seconds = max(60, chunk_days * 86400)
    results: List[Dict[str, Any]] = []

    for market in item.get("markets", []):
        token_id = market.get("yes_token_id")
        market_id = market.get("id")
        if not token_id or not market_id:
            continue

        out_path = family_dir / f"{market_id}.csv"
        if skip_existing and out_path.exists():
            results.append({"market_id": market_id, "path": str(out_path), "skipped": True})
            continue

        seen: set[int] = set()
        rows_written = 0
        with out_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "ts",
                    "ts_iso",
                    "price",
                    "event_slug",
                    "market_id",
                    "market_question",
                    "yes_token_id",
                    "condition_id",
                    "fidelity_minutes"
                ]
            )

            for window_start, window_end in iter_windows(start_ts, end_ts, chunk_seconds):
                payload = http_get_json(
                    POLY_PRICE_URL,
                    params={
                        "market": str(token_id),
                        "fidelity": str(fidelity_minutes),
                        "startTs": str(window_start),
                        "endTs": str(window_end),
                    },
                )
                for point in payload.get("history", []):
                    ts = int(point.get("t"))
                    price = normalize_float(point.get("p"))
                    if price is None or ts in seen or ts < start_ts or ts > end_ts:
                        continue
                    seen.add(ts)
                    writer.writerow(
                        [
                            ts,
                            dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat(),
                            price,
                            item["slug"],
                            market_id,
                            market.get("question"),
                            token_id,
                            market.get("condition_id"),
                            fidelity_minutes,
                        ]
                    )
                    rows_written += 1
                time.sleep(pause_seconds)

        results.append(
            {
                "market_id": market_id,
                "path": str(out_path),
                "rows_written": rows_written,
                "skipped": False,
            }
        )
    return results


def cents_to_dollars(value: Any) -> float | None:
    parsed = normalize_float(value)
    return None if parsed is None else parsed / 100.0


def backfill_kalshi_family(
    item: Dict[str, Any],
    output_root: Path,
    start_ts: int,
    end_ts: int,
    period_interval_minutes: int,
    chunk_days: int,
    pause_seconds: float,
    skip_existing: bool,
) -> List[Dict[str, Any]]:
    series_ticker = item.get("series_ticker")
    if not series_ticker:
        return []

    family_dir = output_root / "kalshi" / item["event_ticker"]
    ensure_dir(family_dir)
    chunk_seconds = max(period_interval_minutes * 60, chunk_days * 86400)
    results: List[Dict[str, Any]] = []

    for market in item.get("markets", []):
        ticker = market.get("ticker")
        if not ticker:
            continue

        out_path = family_dir / f"{ticker}.csv"
        if skip_existing and out_path.exists():
            results.append({"ticker": ticker, "path": str(out_path), "skipped": True})
            continue

        seen: set[int] = set()
        rows_written = 0
        candle_url = KALSHI_CANDLE_URL_TEMPLATE.format(series=series_ticker, ticker=ticker)

        with out_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "ts",
                    "ts_iso",
                    "price_close",
                    "price_previous",
                    "yes_bid",
                    "yes_ask",
                    "volume",
                    "open_interest",
                    "event_ticker",
                    "series_ticker",
                    "ticker",
                    "title",
                    "period_interval_minutes",
                ]
            )

            for window_start, window_end in iter_windows(start_ts, end_ts, chunk_seconds):
                payload = http_get_json(
                    candle_url,
                    params={
                        "start_ts": str(window_start),
                        "end_ts": str(window_end),
                        "period_interval": str(period_interval_minutes),
                    },
                )
                for candle in payload.get("candlesticks", []):
                    ts = int(candle.get("end_period_ts"))
                    if ts in seen or ts < start_ts or ts > end_ts:
                        continue
                    seen.add(ts)
                    price_info = candle.get("price") or {}
                    writer.writerow(
                        [
                            ts,
                            dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat(),
                            cents_to_dollars(price_info.get("close")),
                            cents_to_dollars(price_info.get("previous")),
                            cents_to_dollars((candle.get("yes_bid") or {}).get("close")),
                            cents_to_dollars((candle.get("yes_ask") or {}).get("close")),
                            candle.get("volume"),
                            candle.get("open_interest"),
                            item["event_ticker"],
                            series_ticker,
                            ticker,
                            market.get("title"),
                            period_interval_minutes,
                        ]
                    )
                    rows_written += 1
                time.sleep(pause_seconds)

        results.append(
            {
                "ticker": ticker,
                "path": str(out_path),
                "rows_written": rows_written,
                "skipped": False,
            }
        )
    return results


def main() -> None:
    root = project_root()
    parser = argparse.ArgumentParser(description="Backfill Hormuz market history.")
    parser.add_argument(
        "--catalog",
        default=root / "data/source_catalog/source_catalog.json",
        help="Source catalog JSON path.",
    )
    parser.add_argument(
        "--output",
        default=root / "data/backfill",
        help="Output root directory.",
    )
    parser.add_argument("--start-date", default="2026-03-01", help="UTC start date YYYY-MM-DD.")
    parser.add_argument("--end-date", default=None, help="UTC end date YYYY-MM-DD exclusive.")
    parser.add_argument(
        "--tiers",
        default="tier_1_direct_current,tier_1_direct_historical,tier_2_commodity_proxy",
        help="Comma-separated tiers to include.",
    )
    parser.add_argument("--polymarket-fidelity", type=int, default=60, help="Polymarket fidelity in minutes.")
    parser.add_argument("--polymarket-chunk-days", type=int, default=7, help="Polymarket chunk size in days.")
    parser.add_argument(
        "--kalshi-period-minutes",
        type=int,
        default=60,
        help="Kalshi candle period minutes. 60 is the safe default.",
    )
    parser.add_argument("--kalshi-chunk-days", type=int, default=7, help="Kalshi chunk size in days.")
    parser.add_argument("--pause-seconds", type=float, default=0.2, help="Pause between API calls.")
    parser.add_argument("--skip-existing", action="store_true", help="Skip files that already exist.")
    args = parser.parse_args()

    catalog = load_json(Path(args.catalog))
    output_root = Path(args.output)
    ensure_dir(output_root)

    start_dt = parse_date(args.start_date, is_end=False)
    end_dt = parse_date(args.end_date, is_end=True) if args.end_date else dt.datetime.now(dt.timezone.utc)
    start_ts = utc_timestamp(start_dt)
    end_ts = utc_timestamp(end_dt)
    allowed_tiers = {tier.strip() for tier in args.tiers.split(",") if tier.strip()}

    summary: Dict[str, Any] = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "catalog": args.catalog,
        "output": str(output_root),
        "tiers": sorted(allowed_tiers),
        "polymarket": [],
        "kalshi": [],
    }

    for item in catalog.get("polymarket", []):
        if item.get("tier") not in allowed_tiers or item.get("fetch_error"):
            continue
        try:
            results = backfill_polymarket_family(
                item,
                output_root,
                start_ts,
                end_ts,
                args.polymarket_fidelity,
                args.polymarket_chunk_days,
                args.pause_seconds,
                args.skip_existing,
            )
            summary["polymarket"].append({"family": item["slug"], "results": results})
        except Exception as exc:
            summary["polymarket"].append({"family": item["slug"], "fetch_error": str(exc)})

    for item in catalog.get("kalshi", []):
        if item.get("tier") not in allowed_tiers or item.get("fetch_error"):
            continue
        try:
            results = backfill_kalshi_family(
                item,
                output_root,
                start_ts,
                end_ts,
                args.kalshi_period_minutes,
                args.kalshi_chunk_days,
                args.pause_seconds,
                args.skip_existing,
            )
            summary["kalshi"].append({"family": item["event_ticker"], "results": results})
        except Exception as exc:
            summary["kalshi"].append({"family": item["event_ticker"], "fetch_error": str(exc)})

    summary_path = output_root / "backfill_summary.json"
    write_json(summary_path, summary)
    print(f"Wrote history backfill summary to {summary_path}")


if __name__ == "__main__":
    main()
