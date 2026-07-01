"""High-level runner for schema enrichment."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from fnmatch import fnmatchcase
import json
from pathlib import Path
from typing import Iterable

from .audit import AuditStore, settings_fingerprint, table_fingerprint
from .glossary import GlossaryCatalog
from .models import RunSummary, TablePlan
from .openmetadata import OpenMetadataAccess
from .planner import SchemaEnrichmentPlanner
from .progress_log import TableProgressLog
from .settings import SchemaEnrichmentSettings


class SchemaEnrichmentRunner:
    """Coordinates loading catalogs, planning table patches, and applying them."""

    def __init__(self, settings: SchemaEnrichmentSettings, om: OpenMetadataAccess | None = None):
        self._settings = settings
        self._om = om or OpenMetadataAccess.from_env()

    def close(self) -> None:
        self._om.close()

    def load_glossary_catalog(self) -> GlossaryCatalog:
        csv_catalog = GlossaryCatalog.from_csv_dir(self._settings.glossary_csv_dir)
        live_catalog = self._om.load_live_glossary_catalog()
        return csv_catalog.merge(live_catalog)

    def summarize_glossaries(self) -> dict[str, dict[str, int]]:
        csv_catalog = GlossaryCatalog.from_csv_dir(self._settings.glossary_csv_dir)
        live_catalog = self._om.load_live_glossary_catalog()
        return {
            "csv_terms_by_glossary": csv_catalog.summarize(),
            "live_terms_by_glossary": live_catalog.summarize(),
            "merged_terms_by_glossary": csv_catalog.merge(live_catalog).summarize(),
        }

    def run(
        self,
        table_fqns: Iterable[str] | None = None,
        include_fqn: str | None = None,
        limit: int | None = None,
    ) -> RunSummary:
        catalog = self.load_glossary_catalog()
        available_tags = self._om.load_live_tags()
        planner = SchemaEnrichmentPlanner(catalog, available_tags, self._settings)
        audit = AuditStore(self._settings.audit_file)
        progress_log = TableProgressLog(self._settings.table_progress_log_file)
        settings_hash = settings_fingerprint(self._settings)
        summary = RunSummary(dry_run=self._settings.dry_run)

        tables = self._load_tables(table_fqns, include_fqn, limit)

        def process_table(table: dict) -> tuple[str, TablePlan | None, str | None]:
            table_fqn = table.get("fullyQualifiedName") or ""
            table_hash = table_fingerprint(table)
            if self._settings.skip_completed and audit.is_completed(table_fqn, table_hash, settings_hash):
                return "audit_skipped", None, None

            try:
                plan = planner.plan_table(table)
                if plan.has_changes and not self._settings.dry_run:
                    self._om.patch_table(plan.table_fqn, plan.operations)
                if not self._settings.dry_run:
                    audit.record(
                        table_fqn=table_fqn,
                        table_hash=table_hash,
                        settings_hash=settings_hash,
                        status="success",
                        dry_run=False,
                        parsed_columns=plan.parsed_columns,
                        matched_columns=plan.matched_columns,
                        operations=len(plan.operations),
                    )
                return "processed", plan, None
            except Exception as exc:
                if not self._settings.dry_run:
                    audit.record(
                        table_fqn=table_fqn,
                        table_hash=table_hash,
                        settings_hash=settings_hash,
                        status="error",
                        dry_run=False,
                        error=str(exc),
                    )
                return "error", None, str(exc)

        summary.tables_seen = len(tables)
        max_workers = max(1, self._settings.concurrency)
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(process_table, table): table for table in tables}
            for future in as_completed(futures):
                table = futures[future]
                table_fqn = table.get("fullyQualifiedName") or ""
                status, plan, error = future.result()

                if status == "audit_skipped":
                    summary.tables_skipped_audit += 1
                    progress_log.record(
                        table_fqn=table_fqn,
                        parsed_columns=0,
                        matched_columns=0,
                        operations_applied=0,
                        errors=0,
                    )
                    summary.table_summaries.append(
                        {
                            "table_fqn": table_fqn,
                            "parsed_columns": 0,
                            "matched_columns": 0,
                            "changed_columns": 0,
                            "operations": 0,
                            "unmatched_doc_columns": [],
                            "skipped_reason": "audit_completed",
                            "columns": [],
                        }
                    )
                    continue

                if status == "error":
                    summary.patch_errors += 1
                    progress_log.record(
                        table_fqn=table_fqn,
                        parsed_columns=0,
                        matched_columns=0,
                        operations_applied=0,
                        errors=1,
                    )
                    summary.errors.append({"table_fqn": table_fqn, "error": error or "unknown error"})
                    continue

                if not plan:
                    continue

                if plan.parsed_columns:
                    summary.tables_with_column_docs += 1
                if plan.has_changes:
                    summary.tables_changed += 1
                    summary.operations_planned += len(plan.operations)
                    if not self._settings.dry_run:
                        summary.tables_patched += 1
                progress_log.record(
                    table_fqn=plan.table_fqn,
                    parsed_columns=plan.parsed_columns,
                    matched_columns=plan.matched_columns,
                    operations_applied=len(plan.operations) if plan.has_changes and not self._settings.dry_run else 0,
                    errors=0,
                )
                summary.table_summaries.append(plan.to_summary())

        return summary

    def _load_tables(
        self,
        table_fqns: Iterable[str] | None,
        include_fqn: str | None,
        limit: int | None,
    ) -> list[dict]:
        requested = [item.strip() for item in (table_fqns or []) if item.strip()]
        tables: list[dict] = []
        seen_fqns: set[str] = set()

        def add_table(table: dict | None) -> bool:
            if not table:
                return False
            table_fqn = table.get("fullyQualifiedName") or ""
            if not table_fqn or table_fqn in seen_fqns:
                return False
            if include_fqn and include_fqn not in table_fqn:
                return False
            tables.append(table)
            seen_fqns.add(table_fqn)
            return limit is not None and len(tables) >= limit

        if not requested:
            for table in self._om.list_tables():
                if add_table(table):
                    break
            return tables

        exact_fqns = [item for item in requested if not _has_glob(item)]
        glob_patterns = [item for item in requested if _has_glob(item)]
        prefix_fqns: list[str] = []

        for table_fqn in exact_fqns:
            table = self._om.get_table(table_fqn)
            if table:
                if add_table(table):
                    return tables
            else:
                prefix_fqns.append(table_fqn)

        if prefix_fqns:
            for table in self._om.list_tables():
                table_fqn = table.get("fullyQualifiedName") or ""
                if any(table_fqn.startswith(f"{prefix}.") for prefix in prefix_fqns):
                    if add_table(table):
                        break

        if glob_patterns:
            for table in self._om.list_tables():
                table_fqn = table.get("fullyQualifiedName") or ""
                if any(fnmatchcase(table_fqn, pattern) for pattern in glob_patterns):
                    if add_table(table):
                        break

        return tables


def read_table_fqns(table_file: str | None, table_arg: str | None) -> list[str]:
    fqns: list[str] = []
    if table_arg:
        fqns.extend(item.strip() for item in table_arg.split(",") if item.strip())
    if table_file:
        path = Path(table_file).expanduser()
        with path.open() as handle:
            fqns.extend(line.strip() for line in handle if line.strip() and not line.strip().startswith("#"))
    return fqns


def _has_glob(value: str) -> bool:
    return any(char in value for char in "*?[")


def print_summary(summary: RunSummary, output_json: bool = False) -> None:
    if output_json:
        print(json.dumps(summary.to_dict(), indent=2))
        return

    data = summary.to_dict()
    print("Schema enrichment complete")
    print(f"  Dry run: {data['dry_run']}")
    print(f"  Tables seen: {data['tables_seen']}")
    print(f"  Tables with Column Descriptions: {data['tables_with_column_docs']}")
    print(f"  Tables changed: {data['tables_changed']}")
    print(f"  Tables patched: {data['tables_patched']}")
    print(f"  Tables skipped by audit: {data['tables_skipped_audit']}")
    print(f"  Operations planned: {data['operations_planned']}")
    print(f"  Errors: {data['patch_errors']}")
