"""CLI for DBT documentation driven OpenMetadata schema enrichment."""

from __future__ import annotations

import argparse
import json
import sys

from .runner import SchemaEnrichmentRunner, print_summary, read_table_fqns
from .settings import DEFAULT_CONFIG_PATH, SchemaEnrichmentSettings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Enhance OpenMetadata table schema columns from DBT Column Descriptions sections."
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to schema enrichment JSON config.")
    parser.add_argument("--all", action="store_true", help="Process all catalog tables.")
    parser.add_argument("--tables", help="Comma-separated table FQNs to process.")
    parser.add_argument("--table-file", help="File containing one table FQN per line.")
    parser.add_argument("--include-fqn", help="Only process table FQNs containing this substring.")
    parser.add_argument("--limit", type=int, help="Maximum number of tables to inspect after filters.")
    parser.add_argument("--concurrency", type=int, help="Number of tables to enrich in parallel.")
    parser.add_argument("--audit-file", help="Path to JSONL audit file for completed table tracking.")
    parser.add_argument("--table-progress-log-file", help="Path to human-readable per-table progress log.")
    parser.add_argument("--rerun-completed", action="store_true", help="Ignore audit completion records and process again.")
    parser.add_argument("--apply", action="store_true", help="Apply PATCH operations. Default is dry-run.")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run even if config disables it.")
    parser.add_argument("--overwrite-descriptions", action="store_true", help="Overwrite existing column descriptions.")
    parser.add_argument("--skip-type-updates", action="store_true", help="Do not update column dataTypeDisplay.")
    parser.add_argument("--min-glossary-score", type=float, help="Override glossary match score threshold.")
    parser.add_argument("--summarize-glossaries", action="store_true", help="Print CSV/live glossary organization and exit.")
    parser.add_argument("--output-json", action="store_true", help="Print run summary as JSON.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    settings = SchemaEnrichmentSettings.load(args.config)
    if args.apply:
        settings.dry_run = False
    if args.dry_run:
        settings.dry_run = True
    if args.overwrite_descriptions:
        settings.overwrite_column_descriptions = True
    if args.skip_type_updates:
        settings.update_column_type_display = False
    if args.min_glossary_score is not None:
        settings.min_glossary_score = args.min_glossary_score
    if args.concurrency is not None:
        settings.concurrency = max(1, args.concurrency)
    if args.audit_file:
        settings.audit_file = args.audit_file
    if args.table_progress_log_file:
        settings.table_progress_log_file = args.table_progress_log_file
    if args.rerun_completed:
        settings.skip_completed = False

    table_fqns = read_table_fqns(args.table_file, args.tables)
    if not args.summarize_glossaries and not args.all and not table_fqns:
        print("Provide --all, --tables, --table-file, or --summarize-glossaries.", file=sys.stderr)
        return 2

    runner = SchemaEnrichmentRunner(settings)
    try:
        if args.summarize_glossaries:
            print(json.dumps(runner.summarize_glossaries(), indent=2))
            return 0

        summary = runner.run(table_fqns=table_fqns or None, include_fqn=args.include_fqn, limit=args.limit)
        print_summary(summary, output_json=args.output_json)
        return 1 if summary.patch_errors else 0
    finally:
        runner.close()


if __name__ == "__main__":
    raise SystemExit(main())
