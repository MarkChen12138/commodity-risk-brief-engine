#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from risk_brief_engine.briefing.build_aligned_feature_table_core import main


if __name__ == "__main__":
    main()

