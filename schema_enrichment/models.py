"""Shared data models for schema enrichment."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ColumnDoc:
    """Column metadata parsed from a table description."""

    name: str
    data_type: str
    description: str
    section: str | None = None


@dataclass(frozen=True)
class GlossaryTerm:
    """A glossary term loaded from OpenMetadata or CSV import files."""

    fqn: str
    name: str
    display_name: str = ""
    description: str = ""
    synonyms: tuple[str, ...] = ()
    parent_fqn: str = ""
    glossary_fqn: str = ""
    source: str = "live"

    def labels(self) -> tuple[str, ...]:
        labels = [self.name, self.display_name]
        labels.extend(self.synonyms)
        return tuple(label for label in labels if label)


@dataclass(frozen=True)
class MatchCandidate:
    """A glossary match candidate for a column."""

    term: GlossaryTerm
    score: float
    reason: str


@dataclass
class ColumnPlan:
    """Planned changes for one OpenMetadata column."""

    column_name: str
    column_index: int
    doc: ColumnDoc
    glossary_terms: list[MatchCandidate] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    operations: list[dict[str, Any]] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.operations)


@dataclass
class TablePlan:
    """Planned changes for one OpenMetadata table."""

    table_fqn: str
    parsed_columns: int
    matched_columns: int
    unmatched_doc_columns: list[str] = field(default_factory=list)
    column_plans: list[ColumnPlan] = field(default_factory=list)
    operations: list[dict[str, Any]] = field(default_factory=list)
    skipped_reason: str | None = None

    @property
    def has_changes(self) -> bool:
        return bool(self.operations)

    def to_summary(self) -> dict[str, Any]:
        changed_columns = [plan for plan in self.column_plans if plan.has_changes]
        return {
            "table_fqn": self.table_fqn,
            "parsed_columns": self.parsed_columns,
            "matched_columns": self.matched_columns,
            "changed_columns": len(changed_columns),
            "operations": len(self.operations),
            "unmatched_doc_columns": self.unmatched_doc_columns,
            "skipped_reason": self.skipped_reason,
            "columns": [
                {
                    "name": plan.column_name,
                    "operations": len(plan.operations),
                    "glossary_terms": [
                        {
                            "fqn": match.term.fqn,
                            "score": round(match.score, 3),
                            "reason": match.reason,
                        }
                        for match in plan.glossary_terms
                    ],
                    "tags": plan.tags,
                }
                for plan in changed_columns
            ],
        }


@dataclass
class RunSummary:
    """Summary for a schema enrichment run."""

    dry_run: bool
    tables_seen: int = 0
    tables_with_column_docs: int = 0
    tables_changed: int = 0
    tables_patched: int = 0
    patch_errors: int = 0
    operations_planned: int = 0
    tables_skipped_audit: int = 0
    table_summaries: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "tables_seen": self.tables_seen,
            "tables_with_column_docs": self.tables_with_column_docs,
            "tables_changed": self.tables_changed,
            "tables_patched": self.tables_patched,
            "patch_errors": self.patch_errors,
            "operations_planned": self.operations_planned,
            "tables_skipped_audit": self.tables_skipped_audit,
            "table_summaries": self.table_summaries,
            "errors": self.errors,
        }
