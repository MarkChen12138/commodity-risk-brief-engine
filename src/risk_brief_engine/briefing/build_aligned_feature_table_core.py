#!/usr/bin/env python3
"""
Build a 1-hour aligned feature table for the public-only briefing pipeline.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from .build_report_input_core import (
    build_signal_snapshot,
    clamp,
    history_path_for_observation,
    infer_binary_family,
    infer_range_distribution,
    infer_threshold_ladder,
    infer_timing_ladder,
    parse_news_article_timestamp,
)
from .common import load_json, load_optional_json, project_root, write_json


def to_utc_hour(value: Any) -> Optional[pd.Timestamp]:
    if value in (None, ""):
        return None
    parsed = pd.to_datetime(value, utc=True, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.floor("h")


def load_market_hourly_series(csv_path: Path, *, price_column: str) -> pd.Series:
    if not csv_path.exists():
        return pd.Series(dtype=float)
    try:
        frame = pd.read_csv(csv_path, usecols=["ts_iso", price_column])
    except Exception:
        return pd.Series(dtype=float)
    frame["ts_hour"] = pd.to_datetime(frame["ts_iso"], utc=True, errors="coerce").dt.floor("h")
    frame[price_column] = pd.to_numeric(frame[price_column], errors="coerce")
    frame = frame.dropna(subset=["ts_hour", price_column]).sort_values("ts_hour")
    if frame.empty:
        return pd.Series(dtype=float)
    series = frame.groupby("ts_hour")[price_column].last().sort_index()
    series.index = pd.DatetimeIndex(series.index, tz="UTC")
    return series.astype(float)


def price_column_for_source(source: str) -> str:
    return "price" if source == "polymarket" else "price_close"


def infer_family_normal_prob(family: Dict[str, Any], observations: List[Dict[str, Any]]) -> float:
    family_type = family.get("family_type")
    risk_polarity = family.get("risk_polarity")
    if family_type == "threshold_ladder":
        state = infer_threshold_ladder(observations, risk_polarity)
    elif family_type == "range_distribution":
        state = infer_range_distribution(observations, risk_polarity)
    elif family_type == "timing_ladder":
        state = infer_timing_ladder(observations, risk_polarity)
    else:
        state = infer_binary_family(observations, risk_polarity)
    risk_score = state.get("risk_score")
    if risk_score is None:
        return np.nan
    return clamp(1.0 - float(risk_score), 0.0, 1.0)


def build_series_cache(
    market_families: Iterable[Dict[str, Any]],
    history_root: Optional[Path],
    snapshot_hour: Optional[pd.Timestamp],
) -> Dict[Tuple[str, str, str], pd.Series]:
    cache: Dict[Tuple[str, str, str], pd.Series] = {}
    for family in market_families:
        family_ref = family["family_ref"]
        for observation in family.get("observations", []):
            market_ref = str(observation.get("market_ref"))
            key = (family["source"], family_ref, market_ref)
            if history_root is None:
                series = pd.Series(dtype=float)
            else:
                history_path = history_path_for_observation(family["source"], family_ref, market_ref, history_root)
                series = load_market_hourly_series(history_path, price_column=price_column_for_source(family["source"])) if history_path else pd.Series(dtype=float)
            if snapshot_hour is not None and observation.get("prob_yes") is not None:
                point = pd.Series(
                    [float(observation["prob_yes"])],
                    index=pd.DatetimeIndex([snapshot_hour], tz="UTC"),
                    dtype=float,
                )
                series = point if series.empty else pd.concat([series, point]).sort_index()
                series = series[~series.index.duplicated(keep="last")]
            cache[key] = series
    return cache


def build_family_hourly_normal_series(
    family: Dict[str, Any],
    full_index: pd.DatetimeIndex,
    cache: Dict[Tuple[str, str, str], pd.Series],
) -> pd.Series:
    aligned_series: List[pd.Series] = []
    metas: List[Dict[str, Any]] = []
    for observation in family.get("observations", []):
        key = (family["source"], family["family_ref"], str(observation.get("market_ref")))
        series = cache.get(key)
        if series is None or series.empty:
            continue
        aligned_series.append(series.reindex(full_index).ffill())
        metas.append(
            {
                "market_ref": observation.get("market_ref"),
                "label": observation.get("label"),
                "weight": observation.get("weight"),
                "threshold_value": observation.get("threshold_value"),
                "range_low": observation.get("range_low"),
                "range_high": observation.get("range_high"),
                "range_midpoint": observation.get("range_midpoint"),
                "date_value": observation.get("date_value"),
            }
        )
    if not aligned_series:
        return pd.Series(np.nan, index=full_index, dtype=float)
    matrix = pd.concat(aligned_series, axis=1)
    values: List[float] = []
    for row in matrix.itertuples(index=False, name=None):
        hourly_obs = []
        for meta, prob_yes in zip(metas, row):
            if pd.isna(prob_yes):
                continue
            hourly_obs.append({**meta, "prob_yes": float(prob_yes)})
        values.append(infer_family_normal_prob(family, hourly_obs) if hourly_obs else np.nan)
    return pd.Series(values, index=full_index, dtype=float)


def weighted_average_frame(frame: pd.DataFrame, weights: Dict[str, float]) -> pd.Series:
    if frame.empty:
        return pd.Series(np.nan, index=frame.index, dtype=float)
    matrix = frame.to_numpy(dtype=float)
    weight_vector = np.array([weights.get(column, 1.0) for column in frame.columns], dtype=float)
    valid_mask = np.isfinite(matrix)
    numerator = np.nansum(np.where(valid_mask, matrix * weight_vector, 0.0), axis=1)
    denominator = np.sum(valid_mask * weight_vector, axis=1)
    output = np.divide(
        numerator,
        denominator,
        out=np.full(frame.shape[0], np.nan, dtype=float),
        where=denominator > 0,
    )
    return pd.Series(output, index=frame.index, dtype=float)


def build_market_frame(signal_snapshot: Dict[str, Any], history_root: Optional[Path]) -> Tuple[pd.DataFrame, pd.DatetimeIndex]:
    families = signal_snapshot.get("market_signals") or []
    snapshot_hour = to_utc_hour(signal_snapshot.get("as_of"))
    cache = build_series_cache(families, history_root, snapshot_hour)
    timestamps: List[pd.Timestamp] = []
    for series in cache.values():
        if series.empty:
            continue
        timestamps.extend([series.index.min(), series.index.max()])
    if not timestamps:
        now = snapshot_hour or pd.Timestamp.utcnow().tz_localize("UTC").floor("h")
        full_index = pd.date_range(end=now, periods=24 * 7, freq="1h", tz="UTC")
    else:
        full_index = pd.date_range(start=min(timestamps), end=max(timestamps), freq="1h", tz="UTC")

    family_probs = pd.DataFrame(index=full_index)
    weights: Dict[str, float] = {}
    direct_cols: List[str] = []
    proxy_cols: List[str] = []
    for family in families:
        col = family["family_id"]
        family_probs[col] = build_family_hourly_normal_series(family, full_index, cache)
        weights[col] = family.get("scoring_weight", 1.0)
        if family.get("report_bucket") == "market_direct":
            direct_cols.append(col)
        elif family.get("report_bucket") == "market_proxy":
            proxy_cols.append(col)

    output = pd.DataFrame(index=full_index)
    direct_frame = family_probs[direct_cols] if direct_cols else pd.DataFrame(index=full_index)
    proxy_frame = family_probs[proxy_cols] if proxy_cols else pd.DataFrame(index=full_index)
    output["market_prob_direct_hormuz_normal"] = weighted_average_frame(direct_frame, weights)
    output["market_prob_composite_risk_normal"] = weighted_average_frame(proxy_frame, weights)
    output["market_prob_direct_hormuz_risk"] = 1.0 - output["market_prob_direct_hormuz_normal"]
    output["market_prob_composite_risk"] = 1.0 - output["market_prob_composite_risk_normal"]
    return output, full_index


def build_news_frame(signal_snapshot: Dict[str, Any], full_index: pd.DatetimeIndex) -> pd.DataFrame:
    timestamps: List[pd.Timestamp] = []
    for family in signal_snapshot.get("news_signals") or []:
        for article in family.get("observations") or []:
            parsed = parse_news_article_timestamp(article)
            if parsed is not None:
                timestamps.append(pd.Timestamp(parsed).floor("h"))
    output = pd.DataFrame(index=full_index)
    output["news_article_count_1h"] = 0
    if timestamps:
        series = pd.Series(1, index=pd.DatetimeIndex(timestamps, tz="UTC"))
        counts = series.groupby(level=0).sum().reindex(full_index, fill_value=0)
        output["news_article_count_1h"] = counts.astype(float)
    output["news_article_count_24h"] = output["news_article_count_1h"].rolling(24, min_periods=1).sum()
    return output


def build_social_frame(context_sources: Optional[Dict[str, Any]], full_index: pd.DatetimeIndex) -> pd.DataFrame:
    output = pd.DataFrame(index=full_index)
    output["social_post_count_1h"] = 0.0
    if not context_sources:
        output["social_post_count_24h"] = output["social_post_count_1h"]
        return output
    timestamps: List[pd.Timestamp] = []
    for bundle in context_sources.get("social_discourse") or []:
        for post in bundle.get("posts") or []:
            parsed = to_utc_hour(post.get("created_at"))
            if parsed is not None:
                timestamps.append(parsed)
    if timestamps:
        series = pd.Series(1, index=pd.DatetimeIndex(timestamps, tz="UTC"))
        counts = series.groupby(level=0).sum().reindex(full_index, fill_value=0)
        output["social_post_count_1h"] = counts.astype(float)
    output["social_post_count_24h"] = output["social_post_count_1h"].rolling(24, min_periods=1).sum()
    return output


def build_oil_frame(context_sources: Optional[Dict[str, Any]], full_index: pd.DatetimeIndex) -> pd.DataFrame:
    output = pd.DataFrame(index=full_index)
    for label in ("wti_front_month", "brent_front_month"):
        output[f"oil_{label}_close"] = np.nan
    if not context_sources:
        return output
    series_map = {item.get("label"): item.get("rows") or [] for item in context_sources.get("oil_prices") or []}
    rename_map = {"wti_front_month": "oil_wti_close", "brent_front_month": "oil_brent_close"}
    for label, target in rename_map.items():
        rows = series_map.get(label) or []
        if not rows:
            output[target] = np.nan
            continue
        frame = pd.DataFrame(rows)
        frame["ts_hour"] = pd.to_datetime(frame["date"], utc=True, errors="coerce").dt.floor("h")
        frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
        frame = frame.dropna(subset=["ts_hour", "close"]).sort_values("ts_hour")
        if frame.empty:
            output[target] = np.nan
            continue
        hourly = frame.groupby("ts_hour")["close"].last().reindex(full_index).ffill()
        output[target] = hourly.astype(float)
    output["oil_wti_return_24h"] = output["oil_wti_close"].diff(24)
    output["oil_brent_return_24h"] = output["oil_brent_close"].diff(24)
    return output


def build_summary(aligned: pd.DataFrame) -> Dict[str, Any]:
    last_row = aligned.iloc[-1].to_dict() if not aligned.empty else {}
    return {
        "row_count": int(len(aligned)),
        "start_at": aligned.index.min().isoformat() if not aligned.empty else None,
        "end_at": aligned.index.max().isoformat() if not aligned.empty else None,
        "latest_market_prob_direct_hormuz_normal": last_row.get("market_prob_direct_hormuz_normal"),
        "latest_market_prob_composite_risk": last_row.get("market_prob_composite_risk"),
        "latest_news_article_count_24h": last_row.get("news_article_count_24h"),
        "latest_social_post_count_24h": last_row.get("social_post_count_24h"),
        "latest_oil_wti_close": last_row.get("oil_wti_close"),
    }


def parse_args() -> argparse.Namespace:
    root = project_root()
    parser = argparse.ArgumentParser(description="Build the public-only 1-hour aligned feature table.")
    parser.add_argument("--catalog", type=Path, default=root / "data/source_catalog/source_catalog.json")
    parser.add_argument("--role-mapping", type=Path, default=root / "configs/role_mapping_public.json")
    parser.add_argument("--context-sources", type=Path, default=root / "data/context/context_sources.json")
    parser.add_argument("--history-root", type=Path, default=root / "data/backfill")
    parser.add_argument("--output-csv", type=Path, default=root / "data/features/aligned_features_1h.csv")
    parser.add_argument("--output-summary", type=Path, default=root / "data/features/aligned_features_1h_summary.json")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    source_catalog = load_json(args.catalog)
    role_mapping = load_json(args.role_mapping)
    history_root = args.history_root if args.history_root.exists() else None
    context_sources = load_optional_json(args.context_sources)
    signal_snapshot = build_signal_snapshot(source_catalog, role_mapping, history_root, context_sources)
    market_frame, full_index = build_market_frame(signal_snapshot, history_root)
    news_frame = build_news_frame(signal_snapshot, full_index)
    social_frame = build_social_frame(context_sources, full_index)
    oil_frame = build_oil_frame(context_sources, full_index)
    aligned = pd.concat([market_frame, news_frame, social_frame, oil_frame], axis=1)
    aligned.insert(0, "ts_hour", aligned.index.strftime("%Y-%m-%dT%H:%M:%SZ"))
    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    aligned.to_csv(args.output_csv, index=False)
    write_json(args.output_summary, build_summary(aligned.set_index(pd.DatetimeIndex(full_index))))
    print(f"Wrote aligned features to {args.output_csv}")
    print(f"Wrote aligned feature summary to {args.output_summary}")


if __name__ == "__main__":
    main()
