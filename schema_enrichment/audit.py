"""Append-only audit tracking for schema enrichment runs."""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .settings import SchemaEnrichmentSettings


def _sha256_json(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def table_fingerprint(table: dict[str, Any]) -> str:
    """Fingerprint the source documentation inputs, not enrichment outputs."""

    columns = []
    for column in table.get("columns") or []:
        columns.append(
            {
                "name": column.get("name"),
                "dataType": column.get("dataType"),
                "dataTypeDisplay": column.get("dataTypeDisplay"),
            }
        )

    return _sha256_json(
        {
            "fullyQualifiedName": table.get("fullyQualifiedName"),
            "description": table.get("description"),
            "columns": columns,
        }
    )


def settings_fingerprint(settings: SchemaEnrichmentSettings) -> str:
    """Fingerprint settings that influence planned enrichment output."""

    return _sha256_json(
        {
            "min_glossary_score": settings.min_glossary_score,
            "max_glossary_terms_per_column": settings.max_glossary_terms_per_column,
            "max_tags_per_column": settings.max_tags_per_column,
            "overwrite_column_descriptions": settings.overwrite_column_descriptions,
            "update_column_type_display": settings.update_column_type_display,
            "label_type": settings.label_type,
            "preferred_glossary_prefixes": settings.preferred_glossary_prefixes,
            "tag_rules": settings.tag_rules,
        }
    )


@dataclass(frozen=True)
class AuditRecord:
    """One schema enrichment audit event."""

    timestamp: str
    table_fqn: str
    table_fingerprint: str
    settings_fingerprint: str
    status: str
    dry_run: bool
    parsed_columns: int = 0
    matched_columns: int = 0
    operations: int = 0
    error: str | None = None


class AuditStore:
    """Thread-safe append-only audit file with latest-success lookup."""

    def __init__(self, path: str | Path):
        self._path = Path(path).expanduser()
        self._lock = threading.Lock()
        self._completed: dict[tuple[str, str, str], AuditRecord] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return

        with self._path.open() as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    record = AuditRecord(**data)
                except (TypeError, json.JSONDecodeError):
                    continue
                if record.status == "success" and not record.dry_run:
                    key = (record.table_fqn, record.table_fingerprint, record.settings_fingerprint)
                    self._completed[key] = record

    def is_completed(self, table_fqn: str, fingerprint: str, settings_hash: str) -> bool:
        return (table_fqn, fingerprint, settings_hash) in self._completed

    def record(
        self,
        *,
        table_fqn: str,
        table_hash: str,
        settings_hash: str,
        status: str,
        dry_run: bool,
        parsed_columns: int = 0,
        matched_columns: int = 0,
        operations: int = 0,
        error: str | None = None,
    ) -> None:
        record = AuditRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            table_fqn=table_fqn,
            table_fingerprint=table_hash,
            settings_fingerprint=settings_hash,
            status=status,
            dry_run=dry_run,
            parsed_columns=parsed_columns,
            matched_columns=matched_columns,
            operations=operations,
            error=error,
        )

        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as handle:
                handle.write(json.dumps(asdict(record), sort_keys=True) + "\n")

            if record.status == "success" and not record.dry_run:
                key = (record.table_fqn, record.table_fingerprint, record.settings_fingerprint)
                self._completed[key] = record

