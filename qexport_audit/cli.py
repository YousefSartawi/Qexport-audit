"""Console entry point; no writes to inputs and no hardware access."""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PureWindowsPath
import sys

from . import __version__
from .audit import audit, exit_code, read_contract


def _local(value: str) -> Path:
    if "://" in value or value.startswith(("//", "\\\\")) or PureWindowsPath(value).drive.startswith("\\\\"):
        raise ValueError("Use ordinary local file paths, not URLs or network shares.")
    path = Path(value)
    if not path.is_file():
        raise ValueError("A specified input is not a readable regular local file.")
    return path.resolve(strict=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="qexport-audit", description="Check a QCoDeS-to-NetCDF export without changing either file.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("audit", help="Audit an existing export against one raw run")
    check.add_argument("--db", required=True, help="Local QCoDeS SQLite file")
    check.add_argument("--run-id", required=True, type=int, help="Numeric QCoDeS run ID")
    check.add_argument("--export", required=True, help="Local NetCDF file")
    check.add_argument("--contract", required=True, help="JSON variable and axis mapping")
    check.add_argument("--format", choices=["text", "json"], default="text")
    check.add_argument("--max-points", type=int, default=1_000_000, help="Maximum points per input and series (1–1,000,000)")
    check.add_argument("--show-details", action="store_true", help="Include up to 12 example coordinates per series; values not included")
    dashboard = sub.add_parser("dashboard", help="Start the local browser dashboard")
    dashboard.add_argument("--port", type=int, default=0, help="Local port (default: choose an unused port)")
    dashboard.add_argument("--open", action="store_true", help="Open the private link in your default browser")
    args = parser.parse_args(argv)
    try:
        if args.command == "dashboard":
            from .web import run_dashboard
            return run_dashboard(args.port, open_browser=args.open)
        if args.run_id < 1 or args.run_id > 2**63-1 or not 1 <= args.max_points <= 1_000_000:
            raise ValueError("Use a positive run ID and --max-points between 1 and 1,000,000.")
        db, exported, contract = (_local(name) for name in (args.db, args.export, args.contract))
        report = audit(db, args.run_id, exported, read_contract(contract), args.max_points, args.show_details)
    except (OSError, ValueError) as exc:
        print(f"Input error: {exc}" if isinstance(exc, ValueError) else "Couldn't open a specified local input.", file=sys.stderr)
        return 3
    except ImportError:
        print("A required reader dependency is missing. Install the project and its declared dependencies.", file=sys.stderr)
        return 3
    if args.format == "json":
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print(f"QCoDeS → NetCDF audit: {report['status'].upper()} (run {report['run_id']})")
        for series in report["series"]:
            print(f"  {series['source']} → {series['export']}: {series['status'].upper()}")
            if "reason" in series:
                print("    " + series["reason"])
            for kind, n in series["counts"].items():
                print(f"    {kind.replace('_', ' ')}: {n}")
            for example in series.get("examples", []):
                print(f"    Example {example['kind'].replace('_', ' ')} at {example['coordinates_in_contract_order']}")
            if series.get("run_identifier") == "not_checked":
                print("    Run identity not checked; matching identifiers weren't available.")
            if series.get("unit_labels_checked") == 0:
                print("    No declared unit labels verified.")
        print("Scope: " + report["scope"])
        print("Success compares data; it does not certify hardware or undeclared series.")
    return exit_code(report)
