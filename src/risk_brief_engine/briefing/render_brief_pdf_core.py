#!/usr/bin/env python3
"""
Render the public-only HTML brief to PDF with Playwright.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from .common import project_root


def parse_args() -> argparse.Namespace:
    root = project_root()
    parser = argparse.ArgumentParser(description="Render the public-only HTML brief to PDF.")
    parser.add_argument("--input-html", type=Path, default=root / "output/html/hormuz_public_brief.html")
    parser.add_argument("--output-pdf", type=Path, default=root / "output/pdf/hormuz_public_brief.pdf")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_pdf.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(args.input_html.resolve().as_uri(), wait_until="networkidle")
        page.pdf(path=str(args.output_pdf), format="Letter", print_background=True)
        browser.close()
    print(f"Wrote PDF brief to {args.output_pdf}")


if __name__ == "__main__":
    main()
