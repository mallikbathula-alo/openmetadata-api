"""CLI for SharePoint DSR classification."""

from __future__ import annotations

import argparse

from .runner import SharePointDSRRunner, print_summary
from .settings import DEFAULT_CONFIG_PATH, SharePointDSRSettings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Classify SharePoint documents for DSR and publish to OpenMetadata.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to SharePoint DSR config JSON.")
    parser.add_argument("--apply", action="store_true", help="Publish OpenMetadata entries and write successful audit records.")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run.")
    parser.add_argument("--local-only", action="store_true", help="Use local detectors only; do not call OpenAI.")
    parser.add_argument("--no-publish", action="store_true", help="Classify and write results without publishing to OpenMetadata.")
    parser.add_argument("--concurrency", type=int, help="Number of documents to process in parallel.")
    parser.add_argument("--max-documents", type=int, help="Maximum number of documents to process.")
    parser.add_argument(
        "--document-glob",
        action="append",
        help="Document path/name/URL glob to include. Can be repeated or comma-separated.",
    )
    parser.add_argument("--rerun-completed", action="store_true", help="Ignore audit completion records.")
    parser.add_argument("--output-json", action="store_true", help="Print JSON summary.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    settings = SharePointDSRSettings.load(args.config)
    if args.apply:
        settings.dry_run = False
    if args.dry_run:
        settings.dry_run = True
    if args.local_only:
        settings.local_only = True
    if args.no_publish:
        settings.publish_to_om = False
    if args.concurrency is not None:
        settings.concurrency = max(1, args.concurrency)
    if args.max_documents is not None:
        settings.max_documents = args.max_documents
    if args.document_glob:
        settings.document_globs = [
            item.strip()
            for value in args.document_glob
            for item in value.split(",")
            if item.strip()
        ]
    if args.rerun_completed:
        settings.skip_completed = False

    runner = SharePointDSRRunner(settings)
    try:
        summary = runner.run()
        print_summary(summary, args.output_json)
        return 1 if summary["errors"] else 0
    finally:
        runner.close()


if __name__ == "__main__":
    raise SystemExit(main())
