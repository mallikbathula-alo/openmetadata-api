"""CLI for standalone metric enrichment."""

from __future__ import annotations

import argparse
import sys

from .runner import MetricsEnrichmentRunner, print_json
from .settings import DEFAULT_CONFIG_PATH, MetricsEnrichmentSettings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manage OpenMetadata metrics from local CSV files.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to metrics enrichment JSON config.")
    parser.add_argument("--csv-dir", help="Directory containing metric CSV files.")
    parser.add_argument("--apply", action="store_true", help="Perform writes. Default is dry-run.")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run.")
    parser.add_argument("--summarize", action="store_true", help="Show CSV/live metric summary and exit.")
    parser.add_argument("--provision", action="store_true", help="Create missing OpenMetadata metrics from CSV files.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    settings = MetricsEnrichmentSettings.load(args.config)
    if args.csv_dir:
        settings.metrics_csv_dir = args.csv_dir
    if args.apply:
        settings.dry_run = False
    if args.dry_run:
        settings.dry_run = True

    operations = [args.summarize, args.provision]
    if sum(1 for selected in operations if selected) != 1:
        print("Choose exactly one: --summarize or --provision.", file=sys.stderr)
        return 2

    runner = MetricsEnrichmentRunner(settings)
    try:
        if args.summarize:
            print_json(runner.summarize())
            return 0
        summary = runner.provision()
        print_json(summary)
        return 1 if _has_errors(summary) else 0
    finally:
        runner.close()


def _has_errors(value) -> bool:
    if isinstance(value, dict):
        errors = value.get("errors")
        if errors:
            return True
        return any(_has_errors(child) for child in value.values())
    if isinstance(value, list):
        return any(_has_errors(child) for child in value)
    return False


if __name__ == "__main__":
    raise SystemExit(main())
