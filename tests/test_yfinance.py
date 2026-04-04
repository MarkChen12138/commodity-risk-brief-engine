from __future__ import annotations

from pathlib import Path

import pandas as pd

from risk_brief_engine.data_sources import yfinance as yf_module


def fake_download(*args, **kwargs):
    index = pd.to_datetime(["2026-03-27", "2026-03-28"])
    return pd.DataFrame(
        {
            "Open": [10.0, 11.0],
            "High": [12.0, 13.0],
            "Low": [9.0, 10.0],
            "Close": [11.0, 12.0],
            "Adj Close": [11.0, 12.0],
            "Volume": [100, 120],
        },
        index=index,
    )


def test_build_price_table_and_export(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(yf_module.yf, "download", fake_download)
    frame = yf_module.build_price_table({"CL=F": "wti_front_month"}, dataset="equity")
    assert {"date", "ticker", "series_label", "close"}.issubset(frame.columns)
    assert frame["ticker"].iloc[0] == "CL=F"

    output_dir = tmp_path / "yfinance"
    yf_module.export_data(
        output_dir=output_dir,
        equity_tickers={"XLE": "energy_equity_proxy"},
        rate_tickers={"^TNX": "10y_treasury_yield"},
        vix_tickers={"^VIX": "cboe_volatility_index"},
    )
    assert (output_dir / "yfinance_equity.csv").exists()
    assert (output_dir / "yfinance_rates.csv").exists()
    assert (output_dir / "yfinance_vix.csv").exists()
    assert (output_dir / "yfinance_metadata.json").exists()

