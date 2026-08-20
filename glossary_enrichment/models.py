"""Models for standalone glossary enrichment."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class GlossaryDefinition:
    """A top-level OpenMetadata glossary loaded from CSV."""

    name: str
    display_name: str = ""
    description: str = ""
    source: str = "csv"


@dataclass(frozen=True)
class GlossaryTerm:
    """A glossary term loaded from OpenMetadata or CSV import files."""

    fqn: str
    name: str
    display_name: str = ""
    description: str = ""
    synonyms: tuple[str, ...] = ()
    owner: str = ""
    reviewers: tuple[str, ...] = ()
    parent_fqn: str = ""
    glossary_fqn: str = ""
    source: str = "live"


class GlossaryCatalog:
    """Indexed glossary terms."""

    def __init__(self, terms=(), glossaries=()):
        self.glossaries_by_name: dict[str, GlossaryDefinition] = {}
        for glossary in glossaries:
            if glossary.name:
                self.glossaries_by_name[glossary.name] = glossary
        self.terms_by_fqn: dict[str, GlossaryTerm] = {}
        for term in terms:
            if term.fqn:
                self.terms_by_fqn[term.fqn] = term

    @property
    def glossaries(self) -> list[GlossaryDefinition]:
        return list(self.glossaries_by_name.values())

    @property
    def terms(self) -> list[GlossaryTerm]:
        return list(self.terms_by_fqn.values())

    def summarize(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for term in self.terms:
            glossary = term.glossary_fqn or term.fqn.split(".")[0]
            counts[glossary] = counts.get(glossary, 0) + 1
        return dict(sorted(counts.items()))

    def merge(self, other: "GlossaryCatalog") -> "GlossaryCatalog":
        merged = GlossaryCatalog(self.terms, self.glossaries)
        merged.glossaries_by_name.update(other.glossaries_by_name)
        merged.terms_by_fqn.update(other.terms_by_fqn)
        return merged


@dataclass
class GlossaryProvisionSummary:
    """Counts from CSV glossary provisioning."""

    enabled: bool
    dry_run: bool
    csv_terms: int = 0
    glossaries_created: int = 0
    glossaries_existing: int = 0
    terms_created: int = 0
    terms_existing: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "dry_run": self.dry_run,
            "csv_terms": self.csv_terms,
            "glossaries_created": self.glossaries_created,
            "glossaries_existing": self.glossaries_existing,
            "terms_created": self.terms_created,
            "terms_existing": self.terms_existing,
            "errors": self.errors,
        }


@dataclass
class GlossaryDeleteSummary:
    """Summary for glossary deletes."""

    dry_run: bool
    requested: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "requested": self.requested,
            "deleted": self.deleted,
            "not_found": self.not_found,
            "errors": self.errors,
        }
