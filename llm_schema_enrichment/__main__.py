"""CLI for LLM-assisted OpenMetadata glossary and tag enrichment."""

from __future__ import annotations

import argparse
import sys

from .runner import LLMSchemaEnrichmentRunner, print_summary, read_table_fqns
from .settings import DEFAULT_CONFIG_PATH, LLMSchemaEnrichmentSettings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Use OpenAI to enrich OpenMetadata tables and columns with descriptions, glossary terms, and tags."
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to LLM schema enrichment JSON config.")
    parser.add_argument("--all", action="store_true", help="Process all catalog tables.")
    parser.add_argument("--tables", help="Comma-separated exact or glob table FQNs to process.")
    parser.add_argument("--table-file", help="File containing one exact or glob table FQN per line.")
    parser.add_argument("--include-fqn", help="Only process table FQNs containing this substring.")
    parser.add_argument("--limit", type=int, help="Maximum number of tables to inspect after filters.")
    parser.add_argument("--concurrency", type=int, help="Number of tables to enrich in parallel.")
    parser.add_argument("--model", help="OpenAI model name.")
    parser.add_argument("--apply", action="store_true", help="Apply provisioning/PATCH operations. Default is dry-run.")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run.")
    parser.add_argument("--audit-file", help="Path to JSONL audit file.")
    parser.add_argument("--table-progress-log-file", help="Path to human-readable per-table progress log.")
    parser.add_argument("--rerun-completed", action="store_true", help="Ignore audit completion records and process again.")
    parser.add_argument("--no-create-missing", action="store_true", help="Do not create missing glossary terms or tags.")
    parser.add_argument("--skip-description-updates", action="store_true", help="Do not update table or column descriptions.")
    parser.add_argument("--overwrite-descriptions", action="store_true", help="Overwrite existing table and column descriptions.")
    parser.add_argument("--output-json", action="store_true", help="Print run summary as JSON.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    settings = LLMSchemaEnrichmentSettings.load(args.config)
    if args.apply:
        settings.dry_run = False
    if args.dry_run:
        settings.dry_run = True
    if args.concurrency is not None:
        settings.concurrency = max(1, args.concurrency)
    if args.model:
        settings.openai_model = args.model
    if args.audit_file:
        settings.audit_file = args.audit_file
    if args.table_progress_log_file:
        settings.table_progress_log_file = args.table_progress_log_file
    if args.rerun_completed:
        settings.skip_completed = False
    if args.no_create_missing:
        settings.create_missing_glossary_terms = False
        settings.create_missing_tags = False
    if args.skip_description_updates:
        settings.update_table_description = False
        settings.update_column_descriptions = False
    if args.overwrite_descriptions:
        settings.overwrite_descriptions = True

    table_fqns = read_table_fqns(args.table_file, args.tables)
    if not args.all and not table_fqns:
        print("Provide --all, --tables, or --table-file.", file=sys.stderr)
        return 2

    runner = LLMSchemaEnrichmentRunner(settings)
    try:
        summary = runner.run(table_fqns=table_fqns or None, include_fqn=args.include_fqn, limit=args.limit)
        print_summary(summary, output_json=args.output_json)
        return 1 if summary["patch_errors"] else 0
    finally:
        runner.close()


if __name__ == "__main__":
    raise SystemExit(main())
