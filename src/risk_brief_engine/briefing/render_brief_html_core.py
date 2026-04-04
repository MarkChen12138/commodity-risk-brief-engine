#!/usr/bin/env python3
"""
Render the public-only Hormuz brief as HTML.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .common import load_json, project_root


def pct(value: Any, digits: int = 1) -> str:
    if value is None:
        return "--"
    return f"{float(value) * 100:.{digits}f}%"


def signed_pts(value: Any, digits: int = 1) -> str:
    if value is None:
        return "--"
    return f"{float(value) * 100:+.{digits}f} pts"


def signed_number(value: Any, digits: int = 1) -> str:
    if value is None:
        return "--"
    return f"{float(value):+.{digits}f}"


def build_context(report: Dict[str, Any]) -> Dict[str, Any]:
    summary = report.get("summary", {})
    scenarios = report.get("scenario_inputs", {}).get("scenario_set", [])
    signals = report.get("signals", {}).get("signal_alignment", {})
    evidence = report.get("evidence", {})
    page_titles = report.get("rendering_hints", {})
    return {
        "title": "Hormuz Strait Risk Brief",
        "report": report,
        "summary": summary,
        "scenarios": scenarios,
        "signals": signals,
        "evidence": evidence,
        "page_titles": page_titles,
        "fmt": {
            "pct": pct,
            "signed_pts": signed_pts,
            "signed_number": signed_number,
        },
    }


def parse_args() -> argparse.Namespace:
    root = project_root()
    parser = argparse.ArgumentParser(description="Render the public-only Hormuz brief as HTML.")
    parser.add_argument("--input", type=Path, default=root / "data/report/report_input.json")
    parser.add_argument("--output", type=Path, default=root / "output/html/hormuz_public_brief.html")
    parser.add_argument("--template", type=Path, default=root / "templates/hormuz_brief_report_simple.html.j2")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    report = load_json(args.input)
    env = Environment(
        loader=FileSystemLoader(str(args.template.parent)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template(args.template.name)
    html = template.render(**build_context(report))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html, encoding="utf-8")
    print(f"Wrote HTML brief to {args.output}")


if __name__ == "__main__":
    main()
