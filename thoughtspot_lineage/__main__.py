"""CLI for ThoughtSpot to OpenMetadata lineage ingestion."""

from __future__ import annotations

import argparse
import sys

from .runner import DEFAULT_CERTIFIED_MODEL_TAG, ThoughtSpotLineageRunner, print_summary, read_liveboard_ids, read_model_ids
from .settings import DEFAULT_CONFIG_PATH, ThoughtSpotLineageSettings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ingest ThoughtSpot Liveboard lineage into OpenMetadata.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to ThoughtSpot lineage JSON config.")
    parser.add_argument("--all", action="store_true", help="Process all ThoughtSpot Liveboards visible to the token.")
    parser.add_argument("--liveboard-ids", help="Comma-separated ThoughtSpot Liveboard GUIDs.")
    parser.add_argument("--liveboard-file", help="File containing one ThoughtSpot Liveboard GUID per line.")
    parser.add_argument("--model-ids", help="Comma-separated ThoughtSpot model/worksheet GUIDs.")
    parser.add_argument("--model-file", help="File containing one ThoughtSpot model/worksheet GUID per line.")
    parser.add_argument("--model-tag", help="Process ThoughtSpot models with this tag, e.g. Certified Model.")
    parser.add_argument("--certified-models", action="store_true", help="Process models tagged Certified Model.")
    parser.add_argument("--certify-models", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--limit", type=int, help="Maximum number of Liveboards to inspect.")
    parser.add_argument("--liveboard-scan-limit", type=int, help="Maximum number of Liveboards to scan for model associations.")
    parser.add_argument("--db-service-prefix", action="append", help="OpenMetadata table FQN prefix, e.g. Redshift or Redshift.dev.")
    parser.add_argument("--concurrency", type=int, help="Number of Liveboards to process in parallel.")
    parser.add_argument("--audit-file", help="Path to JSONL audit file.")
    parser.add_argument("--progress-log-file", help="Path to human-readable Liveboard progress log.")
    parser.add_argument("--plan-file", help="Path to JSON lineage plan output.")
    parser.add_argument("--lineage-only", action="store_true", help="Do not create missing ThoughtSpot dashboard/data-model assets.")
    parser.add_argument("--refresh-assets", action="store_true", help="Refresh existing OM dashboard/data-model assets with PUT.")
    parser.add_argument("--rerun-completed", action="store_true", help="Ignore audit completion records and process again.")
    parser.add_argument("--include-associated-tml", action="store_true", help="Ask ThoughtSpot TML export for associated objects.")
    parser.add_argument("--apply", action="store_true", help="Create assets and lineage in OpenMetadata. Default is dry-run.")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run even if config disables it.")
    parser.add_argument("--output-json", action="store_true", help="Print run summary as JSON.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    settings = ThoughtSpotLineageSettings.load(args.config)
    if args.apply:
        settings.dry_run = False
    if args.dry_run:
        settings.dry_run = True
    if args.concurrency is not None:
        settings.concurrency = max(1, args.concurrency)
    if args.db_service_prefix:
        settings.db_service_prefixes = args.db_service_prefix
    if args.audit_file:
        settings.audit_file = args.audit_file
    if args.progress_log_file:
        settings.progress_log_file = args.progress_log_file
    if args.plan_file:
        settings.plan_file = args.plan_file
    if args.lineage_only:
        settings.create_dashboard_assets = False
    if args.refresh_assets:
        settings.refresh_existing_assets = True
    if args.rerun_completed:
        settings.skip_completed = False
    if args.include_associated_tml:
        settings.include_associated_tml = True

    liveboard_ids = read_liveboard_ids(args.liveboard_file, args.liveboard_ids)
    model_ids = read_model_ids(args.model_file, args.model_ids)
    model_tag = args.model_tag
    if args.certified_models or args.certify_models:
        model_tag = model_tag or DEFAULT_CERTIFIED_MODEL_TAG

    if not args.all and not liveboard_ids and not model_ids and not model_tag:
        print("Provide --all, --liveboard-ids, --liveboard-file, --model-ids, --model-file, or --model-tag.", file=sys.stderr)
        return 2

    runner = ThoughtSpotLineageRunner(settings)
    try:
        if model_ids or model_tag:
            summary = runner.run_models(
                model_ids=model_ids or None,
                model_tag=model_tag,
                limit=args.limit,
                liveboard_scan_limit=args.liveboard_scan_limit,
            )
        else:
            summary = runner.run(liveboard_ids=liveboard_ids or None, limit=args.limit)
        print_summary(summary, output_json=args.output_json)
        return 1 if summary.errors else 0
    finally:
        runner.close()


if __name__ == "__main__":
    raise SystemExit(main())
