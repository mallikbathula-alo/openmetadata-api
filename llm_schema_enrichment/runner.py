"""Concurrent LLM-assisted schema enrichment runner."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Iterable

from src.asset_provisioner import AssetProvisioner

from schema_enrichment.audit import AuditStore, table_fingerprint
from schema_enrichment.glossary import GlossaryCatalog
from schema_enrichment.openmetadata import OpenMetadataAccess
from schema_enrichment.progress_log import TableProgressLog

from .context import build_table_context
from .models import LLMTableResult
from .openai_client import OpenAILLMClient
from .patcher import LLMSchemaPatcher
from .policy import apply_blank_description_fallbacks, apply_sensitive_data_fallbacks
from .settings import LLMSchemaEnrichmentSettings


PROMPT_VERSION = "llm-schema-enrichment-v3"


class LLMSchemaEnrichmentRunner:
    """Coordinates OpenAI inference, provisioning, patching, and auditing."""

    def __init__(
        self,
        settings: LLMSchemaEnrichmentSettings,
        om: OpenMetadataAccess | None = None,
        llm_client: OpenAILLMClient | None = None,
    ):
        self._settings = settings
        self._om = om or OpenMetadataAccess.from_env()
        self._llm = llm_client or OpenAILLMClient(settings)

    def close(self) -> None:
        self._om.close()
        close = getattr(self._llm, "close", None)
        if close:
            close()

    def run(
        self,
        table_fqns: Iterable[str] | None = None,
        include_fqn: str | None = None,
        limit: int | None = None,
    ) -> dict:
        catalog = self._om.load_live_glossary_catalog()
        available_tags = self._om.load_live_tags()
        audit = AuditStore(self._settings.audit_file)
        progress_log = TableProgressLog(self._settings.table_progress_log_file)
        settings_hash = self._settings_hash()

        tables = self._load_tables(table_fqns, include_fqn, limit)
        summary = {
            "dry_run": self._settings.dry_run,
            "tables_seen": len(tables),
            "tables_changed": 0,
            "tables_patched": 0,
            "tables_skipped_audit": 0,
            "columns_seen": 0,
            "columns_matched": 0,
            "operations_planned": 0,
            "patch_errors": 0,
            "table_summaries": [],
            "errors": [],
        }

        def process_table(table: dict) -> dict:
            table_fqn = table.get("fullyQualifiedName") or ""
            table_hash = table_fingerprint(table)
            if self._settings.skip_completed and audit.is_completed(table_fqn, table_hash, settings_hash):
                return {
                    "status": "audit_skipped",
                    "table_fqn": table_fqn,
                    "columns_seen": len(table.get("columns") or []),
                    "columns_matched": 0,
                    "operations": 0,
                }

            try:
                lineage = self._om.get_table_lineage(table_fqn)
                if lineage:
                    table = dict(table)
                    table["_lineage"] = lineage
                llm_result = self._enrich_table(table, catalog, available_tags)
                apply_sensitive_data_fallbacks(table, llm_result, self._settings, available_tags)
                apply_blank_description_fallbacks(table, llm_result, self._settings)
                provisioner = AssetProvisioner(self._om.client)
                patcher = LLMSchemaPatcher(
                    provisioner,
                    self._settings,
                    set(catalog.terms_by_fqn),
                    set(available_tags),
                )
                operations, matched_columns = patcher.build_operations(
                    table,
                    llm_result.table,
                    llm_result.columns,
                    dry_run=self._settings.dry_run,
                )
                if operations and not self._settings.dry_run:
                    self._om.patch_table(table_fqn, operations)
                if not self._settings.dry_run:
                    audit.record(
                        table_fqn=table_fqn,
                        table_hash=table_hash,
                        settings_hash=settings_hash,
                        status="success",
                        dry_run=False,
                        parsed_columns=len(table.get("columns") or []),
                        matched_columns=matched_columns,
                        operations=len(operations),
                    )
                return {
                    "status": "processed",
                    "table_fqn": table_fqn,
                    "columns_seen": len(table.get("columns") or []),
                    "columns_matched": matched_columns,
                    "operations": len(operations),
                }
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
                return {
                    "status": "error",
                    "table_fqn": table_fqn,
                    "columns_seen": len(table.get("columns") or []),
                    "columns_matched": 0,
                    "operations": 0,
                    "error": str(exc),
                }

        with ThreadPoolExecutor(max_workers=max(1, self._settings.concurrency)) as executor:
            futures = [executor.submit(process_table, table) for table in tables]
            for future in as_completed(futures):
                result = future.result()
                status = result["status"]
                errors = 1 if status == "error" else 0
                progress_log.record(
                    table_fqn=result["table_fqn"],
                    parsed_columns=result["columns_seen"],
                    matched_columns=result["columns_matched"],
                    operations_planned=result["operations"],
                    operations_applied=result["operations"] if not self._settings.dry_run else 0,
                    dry_run=self._settings.dry_run,
                    errors=errors,
                )

                if status == "audit_skipped":
                    summary["tables_skipped_audit"] += 1
                elif status == "error":
                    summary["patch_errors"] += 1
                    summary["errors"].append({"table_fqn": result["table_fqn"], "error": result.get("error", "")})
                else:
                    summary["columns_seen"] += result["columns_seen"]
                    summary["columns_matched"] += result["columns_matched"]
                    summary["operations_planned"] += result["operations"]
                    if result["operations"]:
                        summary["tables_changed"] += 1
                        if not self._settings.dry_run:
                            summary["tables_patched"] += 1
                summary["table_summaries"].append(result)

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

    def _settings_hash(self) -> str:
        payload = {
            "prompt_version": PROMPT_VERSION,
            "model": self._settings.openai_model,
            "max_output_tokens": self._settings.max_output_tokens,
            "retry_max_output_tokens": self._settings.retry_max_output_tokens,
            "min_confidence": self._settings.min_confidence,
            "max_glossary_terms_per_column": self._settings.max_glossary_terms_per_column,
            "max_tags_per_column": self._settings.max_tags_per_column,
            "bootstrap_tag_catalog_file": self._settings.bootstrap_tag_catalog_file,
            "max_bootstrap_tag_candidates": self._settings.max_bootstrap_tag_candidates,
            "max_columns_per_llm_call": self._settings.max_columns_per_llm_call,
            "enable_sensitive_data_fallbacks": self._settings.enable_sensitive_data_fallbacks,
            "enable_blank_description_fallbacks": self._settings.enable_blank_description_fallbacks,
            "sensitive_column_rules": self._settings.sensitive_column_rules,
            "create_missing_glossary_terms": self._settings.create_missing_glossary_terms,
            "create_missing_tags": self._settings.create_missing_tags,
            "mutually_exclusive_tag_classifications": self._settings.mutually_exclusive_tag_classifications,
            "allow_new_mutually_exclusive_tags": self._settings.allow_new_mutually_exclusive_tags,
            "update_table_description": self._settings.update_table_description,
            "update_column_descriptions": self._settings.update_column_descriptions,
            "overwrite_descriptions": self._settings.overwrite_descriptions,
            "default_glossary": self._settings.default_glossary,
            "default_classification": self._settings.default_classification,
        }
        import hashlib

        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def _enrich_table(
        self,
        table: dict,
        catalog: GlossaryCatalog,
        available_tags: set[str],
    ) -> LLMTableResult:
        columns = table.get("columns") or []
        chunk_size = max(1, self._settings.max_columns_per_llm_call)
        if len(columns) <= chunk_size:
            context = build_table_context(table, catalog, available_tags, self._settings)
            return self._llm.enrich_table(context)

        merged = LLMTableResult(table_fqn=table.get("fullyQualifiedName") or "")
        for start in range(0, len(columns), chunk_size):
            chunk_table = dict(table)
            chunk_table["columns"] = columns[start : start + chunk_size]
            context = build_table_context(chunk_table, catalog, available_tags, self._settings)
            context["column_chunk"] = {
                "start": start,
                "end": min(start + chunk_size, len(columns)),
                "total_columns": len(columns),
            }
            chunk_result = self._llm.enrich_table(context)
            if not merged.table.description and chunk_result.table.description:
                merged.table.description = chunk_result.table.description
            merged.table.glossary_terms = _merge_actions_by_fqn(
                merged.table.glossary_terms,
                chunk_result.table.glossary_terms,
            )
            merged.table.tags = _merge_actions_by_fqn(merged.table.tags, chunk_result.table.tags)
            merged.columns.extend(chunk_result.columns)
        return merged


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


def _merge_actions_by_fqn(existing: list, incoming: list) -> list:
    by_fqn = {action.fqn.lower(): action for action in existing if action.fqn}
    for action in incoming:
        key = action.fqn.lower()
        if not key:
            continue
        current = by_fqn.get(key)
        if current is None or action.confidence > current.confidence:
            by_fqn[key] = action
    return list(by_fqn.values())


def print_summary(summary: dict, output_json: bool = False) -> None:
    if output_json:
        print(json.dumps(summary, indent=2))
        return
    print("LLM schema enrichment complete")
    print(f"  Dry run: {summary['dry_run']}")
    print(f"  Tables seen: {summary['tables_seen']}")
    print(f"  Tables patched: {summary['tables_patched']}")
    print(f"  Tables skipped by audit: {summary['tables_skipped_audit']}")
    print(f"  Columns seen: {summary['columns_seen']}")
    print(f"  Columns matched: {summary['columns_matched']}")
    print(f"  Operations planned: {summary['operations_planned']}")
    print(f"  Errors: {summary['patch_errors']}")
