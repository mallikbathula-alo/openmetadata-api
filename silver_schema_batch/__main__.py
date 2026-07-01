"""CLI for unattended Silver schema enrichment."""

from __future__ import annotations

import argparse
import json

from .runner import (
    DEFAULT_LOG_PREFIX,
    DEFAULT_TABLE_PATTERN,
    SilverSchemaBatchRunner,
    SilverSchemaBatchSettings,
    parse_table_patterns,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run unattended OpenMetadata LLM schema enrichment for Silver tables."
    )
    parser.add_argument(
        "--tables",
        default=None,
        help="Comma-separated exact, prefix, or glob table FQNs. Default: Redshift.dev.silver.*",
    )
    parser.add_argument("--table-file", help="File containing one exact, prefix, or glob table FQN per line.")
    parser.add_argument("--llm-config", default="config/llm_schema_enrichment.json", help="LLM config JSON path.")
    parser.add_argument("--log-prefix", default=DEFAULT_LOG_PREFIX, help="Output artifact prefix.")
    parser.add_argument("--limit", type=int, help="Maximum number of discovered tables.")
    parser.add_argument("--concurrency", type=int, default=4, help="Number of tables to enrich in parallel.")
    parser.add_argument("--max-retries", type=int, default=2, help="Residual retry count after the first pass.")
    parser.add_argument("--operation-retries", type=int, default=2, help="Retries for failed OM/OpenAI phases.")
    parser.add_argument("--retry-backoff-seconds", type=float, default=5.0, help="Base retry backoff in seconds.")
    parser.add_argument("--heartbeat-interval-seconds", type=float, default=30.0, help="Heartbeat write interval.")
    parser.add_argument(
        "--quarantine-after-attempts",
        type=int,
        default=2,
        help="Quarantine tables after this many table-level enrichment errors. Use 0 to disable.",
    )
    parser.add_argument("--apply", action="store_true", help="Apply cleanup and enrichment changes.")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run even if --apply is supplied.")
    parser.add_argument("--resume", action="store_true", help="Resume from checkpoint/residual artifacts.")
    parser.add_argument("--no-create-missing", action="store_true", default=True, help="Do not create new tags/glossary.")
    parser.add_argument("--allow-create-missing", action="store_true", help="Allow LLM enrichment to create missing tags/glossary.")
    parser.add_argument("--keep-data-products", action="store_true", help="Do not remove Data Product mappings first.")
    parser.add_argument("--respect-audit", action="store_true", help="Let LLM enrichment skip previously completed tables.")
    parser.add_argument("--output-json", action="store_true", help="Print final summary as JSON.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    apply = args.apply and not args.dry_run
    settings = SilverSchemaBatchSettings(
        table_patterns=parse_table_patterns(args.tables, args.table_file),
        llm_config=args.llm_config,
        log_prefix=args.log_prefix,
        apply=apply,
        no_create_missing=not args.allow_create_missing,
        remove_data_products=not args.keep_data_products,
        concurrency=max(1, args.concurrency),
        max_retries=max(0, args.max_retries),
        operation_retries=max(0, args.operation_retries),
        retry_backoff_seconds=max(0.0, args.retry_backoff_seconds),
        heartbeat_interval_seconds=max(0.0, args.heartbeat_interval_seconds),
        quarantine_after_attempts=max(0, args.quarantine_after_attempts),
        limit=args.limit,
        respect_audit=args.respect_audit,
        resume=args.resume,
    )

    runner = SilverSchemaBatchRunner(settings)
    try:
        summary = runner.run()
    finally:
        runner.close()

    if args.output_json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        final = summary["final"]
        print(f"Tables seen: {summary['tables_seen']}")
        print(f"Missing column description tables: {final['tables_with_missing_column_descriptions']}")
        print(f"Missing column descriptions: {final['missing_column_descriptions']}")
        print(f"Tables with Data Products: {final['tables_with_data_products']}")
        if summary.get("quarantined_tables"):
            print(f"Quarantined tables: {len(summary['quarantined_tables'])}")
        print(f"Success: {summary['success']}")
        print(f"Final summary: {summary['artifacts']['final_summary']}")
        if not summary["success"]:
            print("Findings:")
            for finding in summary.get("diagnosis", {}).get("findings", []):
                print(f"- {finding}")
            print(f"Next command: {summary.get('diagnosis', {}).get('next_command', '')}")

    return 0 if summary["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
