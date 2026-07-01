"""Data models for ThoughtSpot lineage ingestion."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class ThoughtSpotObject:
    """Minimal ThoughtSpot metadata object."""

    identifier: str
    name: str
    object_type: str
    description: str | None = None
    source_url: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TMLDocument:
    """TML export result with parsed document content."""

    identifier: str
    name: str
    object_type: str
    document: dict[str, Any]
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceTableRef:
    """Database table reference discovered in ThoughtSpot TML."""

    raw: str
    table: str
    database: str | None = None
    schema: str | None = None
    connection: str | None = None


@dataclass(frozen=True)
class DataModelLineage:
    """ThoughtSpot worksheet/model lineage extracted from TML."""

    identifier: str
    name: str
    columns: list[dict[str, Any]]
    source_tables: list[SourceTableRef]
    source_url: str | None = None


@dataclass
class LiveboardResult:
    """Per-liveboard processing result."""

    liveboard_id: str
    liveboard_name: str
    status: str
    data_models_parsed: int = 0
    source_tables_parsed: int = 0
    om_tables_matched: int = 0
    om_tables_missing: int = 0
    lineage_operations_planned: int = 0
    lineage_operations_applied: int = 0
    errors: list[str] = field(default_factory=list)
    data_model_ids: list[str] = field(default_factory=list)
    missing_table_candidates: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RunSummary:
    """Top-level ThoughtSpot lineage run summary."""

    dry_run: bool
    liveboards_seen: int = 0
    liveboards_processed: int = 0
    liveboards_skipped_audit: int = 0
    dashboard_assets_planned: int = 0
    dashboard_assets_applied: int = 0
    data_model_assets_planned: int = 0
    data_model_assets_applied: int = 0
    data_models_parsed: int = 0
    source_tables_parsed: int = 0
    om_tables_matched: int = 0
    om_tables_missing: int = 0
    lineage_operations_planned: int = 0
    lineage_operations_applied: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)
    liveboards: list[dict[str, Any]] = field(default_factory=list)
    models: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
