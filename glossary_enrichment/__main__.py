"""CLI for standalone glossary enrichment."""

from __future__ import annotations

import argparse
import sys

from .runner import GlossaryEnrichmentRunner, print_json
from .settings import DEFAULT_CONFIG_PATH, GlossaryEnrichmentSettings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manage OpenMetadata glossaries from local CSV files.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to glossary enrichment JSON config.")
    parser.add_argument("--csv-dir", help="Directory containing glossary CSV files.")
    parser.add_argument("--apply", action="store_true", help="Perform writes/deletes. Default is dry-run.")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run.")
    parser.add_argument("--summarize", action="store_true", help="Show CSV/live glossary summary and exit.")
    parser.add_argument("--provision", action="store_true", help="Create missing glossaries and glossary terms from CSV files.")
    parser.add_argument("--rebuild-glossary", action="store_true", help="Delete one glossary recursively and import CSV terms.")
    parser.add_argument("--glossary-name", help="Glossary name for --rebuild-glossary. Defaults to config value.")
    parser.add_argument(
        "--delete-all-glossaries",
        action="store_true",
        help="Hard-delete every current OpenMetadata glossary recursively.",
    )
    parser.add_argument(
        "--provision-after-delete",
        action="store_true",
        help="After --delete-all-glossaries, import local CSV glossary terms.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    settings = GlossaryEnrichmentSettings.load(args.config)
    if args.csv_dir:
        settings.glossary_csv_dir = args.csv_dir
    if args.apply:
        settings.dry_run = False
    if args.dry_run:
        settings.dry_run = True

    operations = [
        args.summarize,
        args.provision,
        args.rebuild_glossary,
        args.delete_all_glossaries,
    ]
    if sum(1 for selected in operations if selected) != 1:
        print("Choose exactly one: --summarize, --provision, --rebuild-glossary, or --delete-all-glossaries.", file=sys.stderr)
        return 2
    if args.provision_after_delete and not args.delete_all_glossaries:
        print("--provision-after-delete is only valid with --delete-all-glossaries.", file=sys.stderr)
        return 2

    runner = GlossaryEnrichmentRunner(settings)
    try:
        if args.summarize:
            print_json(runner.summarize())
            return 0
        if args.provision:
            summary = runner.provision()
        elif args.rebuild_glossary:
            glossary_name = args.glossary_name or settings.default_glossary_name
            if not glossary_name:
                print("--glossary-name is required with --rebuild-glossary.", file=sys.stderr)
                return 2
            summary = runner.rebuild(glossary_name)
        else:
            summary = runner.delete_all(provision_after_delete=args.provision_after_delete)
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
