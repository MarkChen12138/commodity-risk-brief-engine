#!/usr/bin/env python3
"""
Run simple lead-lag diagnostics on the aligned feature table.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from .common import project_root, write_json


def safe_corr(a: pd.Series, b: pd.Series) -> Optional[float]:
    frame = pd.concat([a, b], axis=1).dropna()
    if len(frame) < 12:
        return None
    if frame.iloc[:, 0].std() == 0 or frame.iloc[:, 1].std() == 0:
        return None
    return float(frame.iloc[:, 0].corr(frame.iloc[:, 1]))


def find_best_lag(target: pd.Series, driver: pd.Series, *, max_lag_hours: int = 48) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    for lag in range(-max_lag_hours, max_lag_hours + 1):
        shifted = target.shift(-lag)
        corr = safe_corr(driver, shifted)
        rows.append({"lag_hours": lag, "correlation": corr})
    valid = [row for row in rows if row["correlation"] is not None]
    if not valid:
        return {"best_lag_hours": None, "best_correlation": None, "lags": rows}
    best = max(valid, key=lambda row: abs(row["correlation"]))
    return {"best_lag_hours": best["lag_hours"], "best_correlation": best["correlation"], "lags": rows}


def build_feature_frame(df: pd.DataFrame) -> pd.DataFrame:
    frame = df.copy()
    frame["ts_hour"] = pd.to_datetime(frame["ts_hour"], utc=True)
    frame = frame.sort_values("ts_hour").reset_index(drop=True)
    frame["market_prob_direct_hormuz_risk_change_1h"] = frame["market_prob_direct_hormuz_risk"].diff()
    frame["news_article_count_24h_change_1h"] = frame["news_article_count_24h"].diff()
    frame["oil_wti_return_24h_change_1h"] = frame["oil_wti_return_24h"].diff()
    frame["social_post_count_24h_change_1h"] = frame["social_post_count_24h"].diff()
    return frame


def nearest_market_followthrough(frame: pd.DataFrame) -> Optional[int]:
    news_events = frame.index[frame["news_article_count_1h"].fillna(0) > 0].tolist()
    target_move = frame["market_prob_direct_hormuz_risk_change_1h"].abs().fillna(0)
    if not news_events or target_move.max() == 0:
        return None
    threshold = max(target_move.quantile(0.75), 0.01)
    market_events = frame.index[target_move >= threshold].tolist()
    if not market_events:
        return None
    gaps = []
    for news_idx in news_events:
        after = [idx for idx in market_events if idx >= news_idx]
        if after:
            gaps.append(after[0] - news_idx)
    if not gaps:
        return None
    return int(round(float(np.median(gaps))))


def build_summary(frame: pd.DataFrame) -> Dict[str, Any]:
    target = frame["market_prob_direct_hormuz_risk_change_1h"]
    news = frame["news_article_count_24h_change_1h"]
    oil = frame["oil_wti_return_24h_change_1h"]
    social = frame["social_post_count_24h_change_1h"]
    news_lag = find_best_lag(target, news)
    oil_lag = find_best_lag(target, oil)
    social_lag = find_best_lag(target, social)
    last_news_24h = frame["news_article_count_24h"].iloc[-1] if not frame.empty else None
    prev_news_24h = frame["news_article_count_24h"].iloc[-25] if len(frame) >= 25 else (frame["news_article_count_24h"].iloc[0] if not frame.empty else None)
    news_delta = None
    if last_news_24h is not None and prev_news_24h is not None:
        news_delta = float(last_news_24h - prev_news_24h)
    timing_gap = nearest_market_followthrough(frame)
    return {
        "schema_version": "lead_lag_summary.v1",
        "generated_at": pd.Timestamp.utcnow().isoformat(),
        "market_timing_gap_hours": timing_gap if timing_gap is not None else news_lag.get("best_lag_hours"),
        "news_heat_delta_24h": news_delta,
        "ranked_ok_drivers": [
            {
                "driver_key": "news_article_count_24h_change_1h",
                "best_lag_hours": news_lag.get("best_lag_hours"),
                "best_correlation": news_lag.get("best_correlation"),
            },
            {
                "driver_key": "oil_wti_return_24h_change_1h",
                "best_lag_hours": oil_lag.get("best_lag_hours"),
                "best_correlation": oil_lag.get("best_correlation"),
            },
            {
                "driver_key": "social_post_count_24h_change_1h",
                "best_lag_hours": social_lag.get("best_lag_hours"),
                "best_correlation": social_lag.get("best_correlation"),
            },
        ],
    }


def parse_args() -> argparse.Namespace:
    root = project_root()
    parser = argparse.ArgumentParser(description="Run lead-lag diagnostics on the aligned feature table.")
    parser.add_argument("--input-csv", type=Path, default=root / "data/features/aligned_features_1h.csv")
    parser.add_argument("--summary-output", type=Path, default=root / "data/diagnostics/lead_lag_summary.json")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    frame = pd.read_csv(args.input_csv)
    summary = build_summary(build_feature_frame(frame))
    write_json(args.summary_output, summary)
    print(f"Wrote diagnostics summary to {args.summary_output}")


if __name__ == "__main__":
    main()
