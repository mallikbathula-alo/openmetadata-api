"""Unattended batch workflow for Silver table schema enrichment."""

from __future__ import annotations

import json
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from threading import Event, Thread
from typing import Any, Callable, Iterable
from urllib.parse import quote

from llm_schema_enrichment.runner import LLMSchemaEnrichmentRunner
from llm_schema_enrichment.settings import DEFAULT_CONFIG_PATH, LLMSchemaEnrichmentSettings
from schema_enrichment.openmetadata import OpenMetadataAccess
from schema_enrichment.text import compact
from src.http_client import NotFoundError, OMAPIError


DEFAULT_TABLE_PATTERN = "Redshift.dev.silver.*"
DEFAULT_LOG_PREFIX = "logs/silver_schema_batch"


@dataclass
class SilverSchemaBatchSettings:
    """Settings for the unattended Silver batch workflow."""

    table_patterns: list[str] = field(default_factory=lambda: [DEFAULT_TABLE_PATTERN])
    llm_config: str = str(DEFAULT_CONFIG_PATH)
    log_prefix: str = DEFAULT_LOG_PREFIX
    apply: bool = False
    no_create_missing: bool = True
    remove_data_products: bool = True
    concurrency: int = 4
    max_retries: int = 2
    operation_retries: int = 2
    retry_backoff_seconds: float = 5.0
    heartbeat_interval_seconds: float = 30.0
    quarantine_after_attempts: int = 2
    limit: int | None = None
    respect_audit: bool = False
    resume: bool = False


@dataclass
class TableScan:
    """Readback status for a single table."""

    table_fqn: str
    table_id: str = ""
    exists: bool = True
    table_description_missing: bool = False
    total_columns: int = 0
    missing_column_names: list[str] = field(default_factory=list)
    data_products: list[str] = field(default_factory=list)
    duplicate_column_groups: dict[str, list[str]] = field(default_factory=dict)

    @property
    def missing_column_count(self) -> int:
        return len(self.missing_column_names)


@dataclass
class DataProductRemovalResult:
    """Result of removing a table from one or more Data Products."""

    table_fqn: str
    data_products_requested: list[str]
    remove_results: list[dict[str, Any]] = field(default_factory=list)
    after_data_products: list[str] = field(default_factory=list)
    status: str = "skipped"
    error: str | None = None


@dataclass
class QuarantinedTable:
    """A table skipped after repeated enrichment errors."""

    table_fqn: str
    attempts: int
    reason: str
    last_error: str


class SilverSchemaBatchRunner:
    """Run discovery, cleanup, LLM enrichment, verification, and retries."""

    def __init__(
        self,
        settings: SilverSchemaBatchSettings,
        om: OpenMetadataAccess | None = None,
        enrichment_runner_factory: Callable[[LLMSchemaEnrichmentSettings], Any] | None = None,
    ):
        self._settings = settings
        self._om = om or OpenMetadataAccess.from_env()
        self._owns_om = om is None
        self._enrichment_runner_factory = enrichment_runner_factory or (
            lambda llm_settings: LLMSchemaEnrichmentRunner(llm_settings)
        )

    def close(self) -> None:
        if self._owns_om:
            self._om.close()

    def run(self) -> dict[str, Any]:
        prefix = Path(self._settings.log_prefix)
        _ensure_parent(prefix)
        try:
            summary = self._run_impl()
            self._write_checkpoint(
                "complete",
                "completed" if summary.get("success") else "completed_with_errors",
                final_summary=summary.get("artifacts", {}).get("final_summary"),
                success=summary.get("success"),
            )
            return summary
        except Exception as exc:
            summary = self._fatal_summary(exc)
            _write_json(_artifact(prefix, "final_summary.json"), summary)
            self._write_checkpoint("fatal_error", "failed", error=str(exc))
            return summary

    def _run_impl(self) -> dict[str, Any]:
        prefix = Path(self._settings.log_prefix)
        resume_state = self._load_checkpoint() if self._settings.resume else {}
        completed_summary = self._completed_resume_summary(resume_state)
        if completed_summary:
            return completed_summary
        self._write_checkpoint("start", "running")

        tables_file = _artifact(prefix, "tables.txt")
        if self._settings.resume and tables_file.exists():
            table_fqns = _read_lines(tables_file)
            tables = []
        else:
            with self._heartbeat("discover", {"patterns": self._settings.table_patterns}):
                tables = self._with_retries("discover tables", self.discover_tables)
            table_fqns = [table.get("fullyQualifiedName") or "" for table in tables if table.get("fullyQualifiedName")]
            _write_lines(tables_file, table_fqns)
        self._write_checkpoint("discover", "completed", table_count=len(table_fqns), tables_file=str(tables_file))

        with self._heartbeat("baseline_scan", {"tables": len(table_fqns)}):
            baseline = self._with_retries("baseline scan", lambda: self.scan_tables(table_fqns))
        self.write_scan_reports("baseline", baseline)
        self._write_checkpoint("baseline_scan", "completed", summary=_scan_summary(baseline))

        removal_results: list[DataProductRemovalResult] = []
        if self._settings.remove_data_products:
            with self._heartbeat("data_product_removal", {"tables": len(table_fqns)}):
                removal_results = self._with_retries(
                    "data product removal",
                    lambda: self.remove_data_products(baseline),
                )
            self.write_data_product_removal(removal_results)
            self._write_checkpoint("data_product_removal", "completed", summary=_removal_summary(removal_results))
            if self._settings.apply and any(result.status != "skipped" for result in removal_results):
                with self._heartbeat("post_data_product_removal_scan", {"tables": len(table_fqns)}):
                    post_removal_scan = self._with_retries(
                        "post data product removal scan",
                        lambda: self.scan_tables(table_fqns),
                    )
                self.write_scan_reports("post_data_product_removal", post_removal_scan)

        attempts: list[dict[str, Any]] = []
        table_error_counts = dict((resume_state or {}).get("table_error_counts") or {})
        quarantined = self._load_quarantine()
        current_targets = self._resume_targets(table_fqns, resume_state)
        final_scan = baseline
        start_attempt = int((resume_state or {}).get("next_attempt") or 1) if self._settings.resume else 1

        for offset in range(max(0, self._settings.max_retries) + 1):
            attempt = start_attempt + offset
            current_targets = _exclude_quarantined(current_targets, quarantined)
            if not current_targets:
                break

            target_file = _artifact(prefix, f"attempt_{attempt}_targets.txt")
            _write_lines(target_file, current_targets)
            self._write_checkpoint(
                "enrichment",
                "running",
                attempt=attempt,
                current_targets_file=str(target_file),
                current_targets=len(current_targets),
                next_attempt=attempt,
                table_error_counts=table_error_counts,
            )
            with self._heartbeat("enrichment", {"attempt": attempt, "tables": len(current_targets)}):
                enrichment_summary = self._with_retries(
                    f"enrichment attempt {attempt}",
                    lambda: self.run_enrichment(current_targets, attempt),
                )
            self._record_table_errors(enrichment_summary, table_error_counts, quarantined, attempt)

            with self._heartbeat("verification", {"attempt": attempt, "tables": len(table_fqns)}):
                final_scan = self._with_retries("verification scan", lambda: self.scan_tables(table_fqns))
            residual_targets = _residual_table_fqns(final_scan)
            self.write_scan_reports(f"attempt_{attempt}", final_scan)
            residual_file = _artifact(prefix, f"attempt_{attempt}_residual_tables.txt")
            _write_lines(residual_file, residual_targets)
            self._write_quarantine(quarantined)

            attempt_summary = {
                "attempt": attempt,
                "target_tables": len(current_targets),
                "residual_tables": len(residual_targets),
                "quarantined_tables": len(quarantined),
                "enrichment": enrichment_summary,
            }
            attempts.append(attempt_summary)
            _write_json(_artifact(prefix, f"attempt_{attempt}_summary.json"), attempt_summary)
            self._write_checkpoint(
                "verification",
                "completed",
                attempt=attempt,
                last_residual_targets_file=str(residual_file),
                residual_tables=len(residual_targets),
                next_attempt=attempt + 1,
                table_error_counts=table_error_counts,
            )

            if not residual_targets:
                break
            current_targets = residual_targets

        final_data_product_tables = [scan.table_fqn for scan in final_scan if scan.data_products]
        final_missing_description_tables = _residual_table_fqns(final_scan)
        diagnosis = self._diagnose(
            final_scan=final_scan,
            attempts=attempts,
            removal_results=removal_results,
            quarantined=quarantined,
            fatal_error=None,
        )
        summary = {
            "dry_run": not self._settings.apply,
            "resume": self._settings.resume,
            "table_patterns": self._settings.table_patterns,
            "tables_seen": len(table_fqns),
            "baseline": _scan_summary(baseline),
            "data_product_removal": _removal_summary(removal_results),
            "attempts": attempts,
            "final": _scan_summary(final_scan),
            "final_missing_column_description_tables": final_missing_description_tables,
            "final_data_product_tables": final_data_product_tables,
            "quarantined_tables": [asdict(item) for item in quarantined.values()],
            "diagnosis": diagnosis,
            "success": not final_missing_description_tables and not final_data_product_tables and not quarantined,
            "artifacts": {
                "tables": str(_artifact(prefix, "tables.txt")),
                "checkpoint": str(_artifact(prefix, "checkpoint.json")),
                "heartbeat": str(_artifact(prefix, "heartbeat.json")),
                "quarantine": str(_artifact(prefix, "quarantine.json")),
                "final_summary": str(_artifact(prefix, "final_summary.json")),
            },
        }
        _write_json(_artifact(prefix, "final_summary.json"), summary)
        return summary

    def _with_retries(self, label: str, operation: Callable[[], Any]) -> Any:
        attempts = max(1, self._settings.operation_retries + 1)
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                return operation()
            except Exception as exc:
                last_error = exc
                self._write_checkpoint(
                    label,
                    "retrying" if attempt < attempts else "failed",
                    operation_attempt=attempt,
                    operation_attempts=attempts,
                    error=str(exc),
                )
                if attempt >= attempts:
                    break
                time.sleep(max(0.0, self._settings.retry_backoff_seconds) * attempt)
        if last_error:
            raise last_error
        raise RuntimeError(f"{label} failed without an exception")

    def _heartbeat(self, phase: str, details: dict[str, Any] | None = None) -> "Heartbeat":
        return Heartbeat(
            path=_artifact(Path(self._settings.log_prefix), "heartbeat.json"),
            interval_seconds=self._settings.heartbeat_interval_seconds,
            phase=phase,
            details=details or {},
        )

    def _write_checkpoint(self, phase: str, status: str, **extra: Any) -> None:
        path = _artifact(Path(self._settings.log_prefix), "checkpoint.json")
        current = _read_json(path) if path.exists() else {}
        payload = {
            **current,
            "phase": phase,
            "status": status,
            "updated_at": _utc_now(),
            "apply": self._settings.apply,
            "table_patterns": self._settings.table_patterns,
            **extra,
        }
        _write_json(path, payload)
        history_path = _artifact(Path(self._settings.log_prefix), "checkpoint_history.jsonl")
        _append_jsonl(history_path, payload)

    def _load_checkpoint(self) -> dict[str, Any]:
        path = _artifact(Path(self._settings.log_prefix), "checkpoint.json")
        return _read_json(path) if path.exists() else {}

    def _completed_resume_summary(self, checkpoint: dict[str, Any]) -> dict[str, Any] | None:
        if checkpoint.get("status") != "completed":
            return None
        summary_path = _artifact(Path(self._settings.log_prefix), "final_summary.json")
        if not summary_path.exists():
            return None
        summary = _read_json(summary_path)
        if not summary.get("success"):
            return None
        summary["resume_noop"] = True
        return summary

    def _resume_targets(self, all_table_fqns: list[str], checkpoint: dict[str, Any]) -> list[str]:
        if not self._settings.resume:
            return list(all_table_fqns)

        keys = (
            ("current_targets_file", "last_residual_targets_file")
            if checkpoint.get("phase") == "enrichment" and checkpoint.get("status") == "running"
            else ("last_residual_targets_file", "current_targets_file")
        )
        for key in keys:
            path_value = checkpoint.get(key)
            if path_value:
                path = Path(path_value)
                if path.exists():
                    targets = _read_lines(path)
                    if targets:
                        return targets

        latest_residual = _latest_attempt_file(Path(self._settings.log_prefix), "residual_tables")
        if latest_residual:
            targets = _read_lines(latest_residual)
            if targets:
                return targets

        return list(all_table_fqns)

    def _record_table_errors(
        self,
        enrichment_summary: dict[str, Any],
        table_error_counts: dict[str, int],
        quarantined: dict[str, QuarantinedTable],
        attempt: int,
    ) -> None:
        if self._settings.quarantine_after_attempts <= 0:
            return

        for error in enrichment_summary.get("errors") or []:
            table_fqn = error.get("table_fqn") or ""
            if not table_fqn:
                continue
            table_error_counts[table_fqn] = table_error_counts.get(table_fqn, 0) + 1
            if table_error_counts[table_fqn] < self._settings.quarantine_after_attempts:
                continue
            quarantined[table_fqn] = QuarantinedTable(
                table_fqn=table_fqn,
                attempts=table_error_counts[table_fqn],
                reason=f"repeated enrichment errors through attempt {attempt}",
                last_error=error.get("error") or "",
            )

    def _load_quarantine(self) -> dict[str, QuarantinedTable]:
        path = _artifact(Path(self._settings.log_prefix), "quarantine.json")
        if not self._settings.resume or not path.exists():
            return {}
        data = _read_json(path)
        entries = data.get("tables") if isinstance(data, dict) else []
        return {
            item["table_fqn"]: QuarantinedTable(
                table_fqn=item["table_fqn"],
                attempts=int(item.get("attempts") or 0),
                reason=item.get("reason") or "",
                last_error=item.get("last_error") or "",
            )
            for item in entries
            if item.get("table_fqn")
        }

    def _write_quarantine(self, quarantined: dict[str, QuarantinedTable]) -> None:
        path = _artifact(Path(self._settings.log_prefix), "quarantine.json")
        payload = {
            "updated_at": _utc_now(),
            "tables": [asdict(item) for item in sorted(quarantined.values(), key=lambda entry: entry.table_fqn)],
        }
        _write_json(path, payload)
        rows = [
            (item.table_fqn, item.attempts, item.reason, item.last_error)
            for item in sorted(quarantined.values(), key=lambda entry: entry.table_fqn)
        ]
        _write_tsv(
            _artifact(Path(self._settings.log_prefix), "quarantine.tsv"),
            ["table_fqn", "attempts", "reason", "last_error"],
            rows,
        )

    def _diagnose(
        self,
        *,
        final_scan: list[TableScan],
        attempts: list[dict[str, Any]],
        removal_results: list[DataProductRemovalResult],
        quarantined: dict[str, QuarantinedTable],
        fatal_error: str | None,
    ) -> dict[str, Any]:
        findings: list[str] = []
        if fatal_error:
            findings.append(f"Fatal error interrupted the batch: {fatal_error}")

        removal_errors = [result for result in removal_results if result.status == "error"]
        if removal_errors:
            findings.append(f"{len(removal_errors)} table(s) failed Data Product removal.")

        data_product_tables = [scan.table_fqn for scan in final_scan if scan.data_products]
        if data_product_tables:
            findings.append(f"{len(data_product_tables)} table(s) still have Data Product mappings.")

        missing_tables = _residual_table_fqns(final_scan)
        if missing_tables:
            findings.append(f"{len(missing_tables)} table(s) still have missing column descriptions.")

        patch_error_count = sum((attempt.get("enrichment") or {}).get("patch_errors", 0) for attempt in attempts)
        if patch_error_count:
            findings.append(f"{patch_error_count} enrichment patch error(s) were reported.")

        if quarantined:
            findings.append(f"{len(quarantined)} table(s) were quarantined after repeated errors.")

        if not findings:
            findings.append("Final OM readback is clean.")

        return {
            "findings": findings,
            "next_command": self._restart_command(resume=True),
            "residual_file": str(_latest_attempt_file(Path(self._settings.log_prefix), "residual_tables") or ""),
            "checkpoint_file": str(_artifact(Path(self._settings.log_prefix), "checkpoint.json")),
            "heartbeat_file": str(_artifact(Path(self._settings.log_prefix), "heartbeat.json")),
        }

    def _fatal_summary(self, exc: Exception) -> dict[str, Any]:
        prefix = Path(self._settings.log_prefix)
        traceback_text = traceback.format_exc()
        fatal_file = _artifact(prefix, "fatal_error.txt")
        _write_text(fatal_file, traceback_text)
        diagnosis = self._diagnose(
            final_scan=[],
            attempts=[],
            removal_results=[],
            quarantined=self._load_quarantine(),
            fatal_error=str(exc),
        )
        return {
            "dry_run": not self._settings.apply,
            "resume": self._settings.resume,
            "table_patterns": self._settings.table_patterns,
            "tables_seen": 0,
            "baseline": _scan_summary([]),
            "data_product_removal": _removal_summary([]),
            "attempts": [],
            "final": _scan_summary([]),
            "final_missing_column_description_tables": [],
            "final_data_product_tables": [],
            "quarantined_tables": [],
            "fatal_error": str(exc),
            "fatal_error_file": str(fatal_file),
            "diagnosis": diagnosis,
            "success": False,
            "artifacts": {
                "checkpoint": str(_artifact(prefix, "checkpoint.json")),
                "heartbeat": str(_artifact(prefix, "heartbeat.json")),
                "final_summary": str(_artifact(prefix, "final_summary.json")),
            },
        }

    def _restart_command(self, *, resume: bool) -> str:
        parts = [
            "python",
            "-m",
            "silver_schema_batch",
            "--tables",
            _quote_arg(",".join(self._settings.table_patterns)),
            "--concurrency",
            str(self._settings.concurrency),
            "--max-retries",
            str(self._settings.max_retries),
            "--log-prefix",
            _quote_arg(self._settings.log_prefix),
        ]
        if self._settings.apply:
            parts.append("--apply")
        if self._settings.no_create_missing:
            parts.append("--no-create-missing")
        if not self._settings.remove_data_products:
            parts.append("--keep-data-products")
        if resume:
            parts.append("--resume")
        parts.append("--output-json")
        return " ".join(parts)

    def discover_tables(self) -> list[dict[str, Any]]:
        """Discover tables matching exact, prefix, or glob patterns."""

        patterns = [item.strip() for item in self._settings.table_patterns if item.strip()]
        tables: list[dict[str, Any]] = []
        seen: set[str] = set()

        exact_patterns = [pattern for pattern in patterns if not _has_glob(pattern)]
        glob_patterns = [pattern for pattern in patterns if _has_glob(pattern)]
        prefix_patterns: list[str] = []

        for table_fqn in exact_patterns:
            table = self._om.get_table(table_fqn)
            if table:
                if _append_table(tables, seen, table, self._settings.limit):
                    return tables
            else:
                prefix_patterns.append(table_fqn)

        if prefix_patterns or glob_patterns:
            for table in self._om.list_tables():
                table_fqn = table.get("fullyQualifiedName") or ""
                if any(table_fqn.startswith(f"{prefix}.") for prefix in prefix_patterns) or any(
                    fnmatchcase(table_fqn, pattern) for pattern in glob_patterns
                ):
                    if _append_table(tables, seen, table, self._settings.limit):
                        break

        return tables

    def scan_tables(self, table_fqns: Iterable[str]) -> list[TableScan]:
        """Read current OM state for tables."""

        scans: list[TableScan] = []
        for table_fqn in table_fqns:
            table = self._om.get_table(table_fqn)
            if not table:
                scans.append(TableScan(table_fqn=table_fqn, exists=False))
                continue

            columns = table.get("columns") or []
            scans.append(
                TableScan(
                    table_fqn=table_fqn,
                    table_id=table.get("id") or "",
                    exists=True,
                    table_description_missing=not (table.get("description") or "").strip(),
                    total_columns=len(columns),
                    missing_column_names=[
                        column.get("name") or "" for column in columns if not (column.get("description") or "").strip()
                    ],
                    data_products=_data_product_names(table),
                    duplicate_column_groups=_duplicate_column_groups(columns),
                )
            )
        return scans

    def remove_data_products(self, scans: Iterable[TableScan]) -> list[DataProductRemovalResult]:
        """Remove table assets from current Data Products."""

        results: list[DataProductRemovalResult] = []
        for scan in scans:
            if not scan.exists or not scan.data_products:
                continue

            result = DataProductRemovalResult(
                table_fqn=scan.table_fqn,
                data_products_requested=list(scan.data_products),
            )
            if not self._settings.apply:
                result.status = "dry_run"
                results.append(result)
                continue

            try:
                for data_product in scan.data_products:
                    response = self._with_retries(
                        f"remove {scan.table_fqn} from {data_product}",
                        lambda data_product=data_product: self._remove_table_from_data_product(
                            data_product,
                            scan.table_id,
                        ),
                    )
                    result.remove_results.append(
                        {"data_product": data_product, "status_code": response.status_code}
                    )
                after_table = self._om.get_table(scan.table_fqn)
                result.after_data_products = _data_product_names(after_table or {})
                result.status = "verified_empty" if not result.after_data_products else "still_mapped"
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)
            results.append(result)
        return results

    def run_enrichment(self, table_fqns: list[str], attempt: int) -> dict[str, Any]:
        """Run the existing LLM schema enrichment module for target tables."""

        llm_settings = LLMSchemaEnrichmentSettings.load(self._settings.llm_config)
        llm_settings.dry_run = not self._settings.apply
        llm_settings.concurrency = max(1, self._settings.concurrency)
        llm_settings.skip_completed = self._settings.respect_audit
        if self._settings.no_create_missing:
            llm_settings.create_missing_glossary_terms = False
            llm_settings.create_missing_tags = False

        prefix = Path(self._settings.log_prefix)
        llm_settings.audit_file = str(_artifact(prefix, "llm_apply_audit.jsonl"))
        llm_settings.table_progress_log_file = str(_artifact(prefix, "llm_apply_tables.log"))

        runner = self._enrichment_runner_factory(llm_settings)
        try:
            return runner.run(table_fqns=table_fqns)
        finally:
            close = getattr(runner, "close", None)
            if close:
                close()

    def write_scan_reports(self, phase: str, scans: list[TableScan]) -> None:
        prefix = Path(self._settings.log_prefix)
        _write_json(_artifact(prefix, f"{phase}_summary.json"), _scan_summary(scans))
        _write_missing_columns(_artifact(prefix, f"{phase}_missing_column_descriptions.tsv"), scans)
        _write_missing_tables(_artifact(prefix, f"{phase}_missing_table_descriptions.tsv"), scans)
        _write_data_products(_artifact(prefix, f"{phase}_data_products.tsv"), scans)
        _write_duplicate_columns(_artifact(prefix, f"{phase}_duplicate_columns.tsv"), scans)

    def write_data_product_removal(self, results: list[DataProductRemovalResult]) -> None:
        path = _artifact(Path(self._settings.log_prefix), "data_product_removal.jsonl")
        _ensure_parent(path)
        with path.open("w") as handle:
            for result in results:
                handle.write(json.dumps(asdict(result), sort_keys=True) + "\n")

    def _remove_table_from_data_product(self, data_product_fqn: str, table_id: str):
        if not table_id:
            raise ValueError(f"table id is required to remove an asset from {data_product_fqn}")
        payload = {"assets": [{"id": table_id, "type": "table"}]}
        encoded = quote(data_product_fqn, safe="")
        try:
            return self._om.client.put(f"/api/v1/dataProducts/{encoded}/assets/remove", json_data=payload)
        except NotFoundError:
            data_product = self._get_data_product(data_product_fqn)
            data_product_id = data_product.get("id")
            if not data_product_id:
                raise
            return self._om.client.put(f"/api/v1/dataProducts/{data_product_id}/assets/remove", json_data=payload)

    def _get_data_product(self, data_product_fqn: str) -> dict[str, Any]:
        encoded = quote(data_product_fqn, safe="")
        response = self._om.client.get(f"/api/v1/dataProducts/name/{encoded}")
        data = response.data
        if not isinstance(data, dict):
            raise OMAPIError(f"Data Product lookup did not return an object for {data_product_fqn}")
        return data


def parse_table_patterns(tables: str | None, table_file: str | None) -> list[str]:
    patterns: list[str] = []
    if tables:
        patterns.extend(item.strip() for item in tables.split(",") if item.strip())
    if table_file:
        path = Path(table_file).expanduser()
        with path.open() as handle:
            patterns.extend(line.strip() for line in handle if line.strip() and not line.strip().startswith("#"))
    return patterns or [DEFAULT_TABLE_PATTERN]


class Heartbeat:
    """Periodically write a heartbeat file while a phase is active."""

    def __init__(self, path: Path, interval_seconds: float, phase: str, details: dict[str, Any]):
        self._path = path
        self._interval_seconds = max(0.0, interval_seconds)
        self._phase = phase
        self._details = details
        self._stop = Event()
        self._thread: Thread | None = None

    def __enter__(self) -> "Heartbeat":
        self._write("running")
        if self._interval_seconds > 0:
            self._thread = Thread(target=self._loop, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        self._write("failed" if exc else "completed")

    def _loop(self) -> None:
        while not self._stop.wait(self._interval_seconds):
            self._write("running")

    def _write(self, status: str) -> None:
        _write_json(
            self._path,
            {
                "updated_at": _utc_now(),
                "phase": self._phase,
                "status": status,
                "details": self._details,
            },
        )


def _append_table(tables: list[dict[str, Any]], seen: set[str], table: dict[str, Any], limit: int | None) -> bool:
    table_fqn = table.get("fullyQualifiedName") or ""
    if not table_fqn or table_fqn in seen:
        return False
    tables.append(table)
    seen.add(table_fqn)
    return limit is not None and len(tables) >= limit


def _has_glob(value: str) -> bool:
    return any(char in value for char in "*?[")


def _data_product_names(table: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for data_product in table.get("dataProducts") or []:
        name = data_product.get("fullyQualifiedName") or data_product.get("name") or data_product.get("id")
        if name:
            names.append(name)
    return names


def _duplicate_column_groups(columns: list[dict[str, Any]]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for column in columns:
        name = column.get("name") or ""
        key = compact(name)
        if key:
            grouped.setdefault(key, []).append(name)
    return {key: names for key, names in grouped.items() if len(names) > 1}


def _residual_table_fqns(scans: Iterable[TableScan]) -> list[str]:
    return [scan.table_fqn for scan in scans if scan.missing_column_names or not scan.exists]


def _exclude_quarantined(table_fqns: list[str], quarantined: dict[str, QuarantinedTable]) -> list[str]:
    if not quarantined:
        return list(table_fqns)
    return [table_fqn for table_fqn in table_fqns if table_fqn not in quarantined]


def _scan_summary(scans: list[TableScan]) -> dict[str, Any]:
    return {
        "tables_seen": len(scans),
        "tables_missing": sum(1 for scan in scans if not scan.exists),
        "tables_missing_table_description": sum(1 for scan in scans if scan.table_description_missing),
        "tables_with_missing_column_descriptions": sum(1 for scan in scans if scan.missing_column_names),
        "missing_column_descriptions": sum(scan.missing_column_count for scan in scans),
        "tables_with_data_products": sum(1 for scan in scans if scan.data_products),
        "data_product_mappings": sum(len(scan.data_products) for scan in scans),
        "tables_with_duplicate_column_names": sum(1 for scan in scans if scan.duplicate_column_groups),
    }


def _removal_summary(results: list[DataProductRemovalResult]) -> dict[str, Any]:
    return {
        "tables_seen": len(results),
        "tables_verified_empty": sum(1 for result in results if result.status == "verified_empty"),
        "tables_dry_run": sum(1 for result in results if result.status == "dry_run"),
        "tables_still_mapped": sum(1 for result in results if result.status == "still_mapped"),
        "tables_with_errors": sum(1 for result in results if result.status == "error"),
        "remove_calls": sum(len(result.remove_results) for result in results),
    }


def _write_missing_columns(path: Path, scans: list[TableScan]) -> None:
    rows = [
        (
            scan.table_fqn,
            scan.missing_column_count,
            scan.total_columns,
            ",".join(scan.missing_column_names[:20]),
        )
        for scan in scans
        if scan.missing_column_names or not scan.exists
    ]
    _write_tsv(path, ["table_fqn", "missing_columns", "total_columns", "example_missing_columns"], rows)


def _write_missing_tables(path: Path, scans: list[TableScan]) -> None:
    rows = [(scan.table_fqn,) for scan in scans if scan.table_description_missing or not scan.exists]
    _write_tsv(path, ["table_fqn"], rows)


def _write_data_products(path: Path, scans: list[TableScan]) -> None:
    rows = [(scan.table_fqn, ",".join(scan.data_products)) for scan in scans if scan.data_products]
    _write_tsv(path, ["table_fqn", "data_products"], rows)


def _write_duplicate_columns(path: Path, scans: list[TableScan]) -> None:
    rows = []
    for scan in scans:
        for key, names in scan.duplicate_column_groups.items():
            rows.append((scan.table_fqn, key, ",".join(names)))
    _write_tsv(path, ["table_fqn", "normalized_column_name", "column_names"], rows)


def _write_tsv(path: Path, header: list[str], rows: list[tuple[Any, ...]]) -> None:
    lines = ["\t".join(header)]
    lines.extend("\t".join(str(value) for value in row) for row in rows)
    _write_text(path, "\n".join(lines) + "\n")


def _write_lines(path: Path, lines: list[str]) -> None:
    _write_text(path, "\n".join(lines) + ("\n" if lines else ""))


def _read_lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text().splitlines() if line.strip()]


def _write_json(path: Path, data: dict[str, Any]) -> None:
    _write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open() as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _append_jsonl(path: Path, data: dict[str, Any]) -> None:
    _ensure_parent(path)
    with path.open("a") as handle:
        handle.write(json.dumps(data, sort_keys=True) + "\n")


def _write_text(path: Path, content: str) -> None:
    _ensure_parent(path)
    path.write_text(content)


def _latest_attempt_file(prefix: Path, kind: str) -> Path | None:
    pattern = f"{prefix.name}_attempt_*_{kind}.txt"
    candidates = list(prefix.parent.glob(pattern))
    if not candidates:
        return None

    def attempt_number(path: Path) -> int:
        marker = "_attempt_"
        value = path.name.split(marker, 1)[1].split("_", 1)[0]
        try:
            return int(value)
        except ValueError:
            return -1

    return max(candidates, key=attempt_number)


def _artifact(prefix: Path, suffix: str) -> Path:
    return prefix.parent / f"{prefix.name}_{suffix}"


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _quote_arg(value: str) -> str:
    if not value:
        return "''"
    if all(char.isalnum() or char in "._/-:," for char in value):
        return value
    return "'" + value.replace("'", "'\"'\"'") + "'"
