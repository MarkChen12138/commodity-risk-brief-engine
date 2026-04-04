from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

SAMPLE_CSV = """date,ticker,series_label,open,high,low,close,adj_close,volume
2026-03-27,XLE,energy_equity_proxy,10,12,9,11,11,100
2026-03-28,XLE,energy_equity_proxy,11,13,10,12,12,120
"""


def run_script(path: Path, payload: str) -> str:
    result = subprocess.run(
        [sys.executable, str(path)],
        input=payload,
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout


def test_profile_pair_runs():
    mapper = ROOT / "mapreduce/yfinance_profile_mapper.py"
    reducer = ROOT / "mapreduce/yfinance_profile_reducer.py"
    mapped = run_script(mapper, SAMPLE_CSV)
    reduced = run_script(reducer, mapped)
    assert "XLE" in reduced
    assert "row_count" in reduced


def test_clean_pair_runs():
    mapper = ROOT / "mapreduce/yfinance_clean_mapper.py"
    reducer = ROOT / "mapreduce/yfinance_clean_reducer.py"
    mapped = run_script(mapper, SAMPLE_CSV)
    reduced = run_script(reducer, mapped)
    assert "date,ticker,series_label,dataset_type" in reduced
    assert "XLE" in reduced
