"""Load and index glossary terms from CSV files and OpenMetadata."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable

from .models import GlossaryTerm


def _csv_value(row: dict[str, str], key: str) -> str:
    return (row.get(key) or "").strip()


def _parse_synonyms(value: str) -> tuple[str, ...]:
    if not value:
        return ()
    parts = []
    for chunk in value.replace(";", ",").split(","):
        chunk = chunk.strip()
        if chunk:
            parts.append(chunk)
    return tuple(parts)


class GlossaryCatalog:
    """Merged glossary catalog. Live OpenMetadata terms win over CSV duplicates."""

    def __init__(self, terms: Iterable[GlossaryTerm] = ()):
        self.terms_by_fqn: dict[str, GlossaryTerm] = {}
        for term in terms:
            if term.fqn:
                self.terms_by_fqn[term.fqn] = term

    @property
    def terms(self) -> list[GlossaryTerm]:
        return list(self.terms_by_fqn.values())

    @property
    def parent_fqns(self) -> set[str]:
        parents = set()
        for term in self.terms:
            if term.parent_fqn:
                parents.add(term.parent_fqn)
            parts = term.fqn.split(".")
            for index in range(1, len(parts)):
                parents.add(".".join(parts[:index]))
        return parents

    def merge(self, other: "GlossaryCatalog") -> "GlossaryCatalog":
        merged = GlossaryCatalog(self.terms)
        merged.terms_by_fqn.update(other.terms_by_fqn)
        return merged

    def summarize(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for term in self.terms:
            glossary = term.glossary_fqn or term.fqn.split(".")[0]
            counts[glossary] = counts.get(glossary, 0) + 1
        return dict(sorted(counts.items()))

    @classmethod
    def from_csv_dir(cls, csv_dir: str | Path) -> "GlossaryCatalog":
        path = Path(csv_dir).expanduser()
        terms: list[GlossaryTerm] = []
        if not path.exists():
            return cls()

        for csv_path in sorted(path.glob("*.csv")):
            terms.extend(_terms_from_csv(csv_path))
        return cls(terms)


def _terms_from_csv(csv_path: Path) -> list[GlossaryTerm]:
    terms: list[GlossaryTerm] = []
    stem = csv_path.stem
    with csv_path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            name = _csv_value(row, "name*") or _csv_value(row, "name")
            if not name:
                continue

            parent = _csv_value(row, "parent")
            if parent:
                glossary_fqn, parent_fqn = _normalize_parent(parent)
                fqn = f"{parent_fqn or glossary_fqn}.{name}"
            elif stem == "Governance_Parents":
                continue
            elif stem == "Governance_Children":
                continue
            else:
                glossary_fqn = stem
                fqn = f"{glossary_fqn}.{name}"
                parent_fqn = ""

            terms.append(
                GlossaryTerm(
                    fqn=fqn,
                    name=name,
                    display_name=_csv_value(row, "displayName"),
                    description=_csv_value(row, "description"),
                    synonyms=_parse_synonyms(_csv_value(row, "synonyms")),
                    parent_fqn=parent_fqn,
                    glossary_fqn=glossary_fqn,
                    source=f"csv:{csv_path.name}",
                )
            )
    return terms


def glossary_term_from_api(data: dict) -> GlossaryTerm:
    parent = data.get("parent") or {}
    glossary = data.get("glossary") or {}
    synonyms = data.get("synonyms") or []
    if isinstance(synonyms, str):
        parsed_synonyms = _parse_synonyms(synonyms)
    else:
        parsed_synonyms = tuple(str(item) for item in synonyms if item)

    return GlossaryTerm(
        fqn=data.get("fullyQualifiedName") or data.get("name") or "",
        name=data.get("name") or "",
        display_name=data.get("displayName") or "",
        description=data.get("description") or "",
        synonyms=parsed_synonyms,
        parent_fqn=parent.get("fullyQualifiedName") or "",
        glossary_fqn=glossary.get("fullyQualifiedName") or "",
        source="live",
    )


def _normalize_parent(parent: str) -> tuple[str, str]:
    if parent.startswith("Governance."):
        parts = parent.split(".")
        if len(parts) == 2:
            return parts[1], ""
        return parts[1], ".".join(parts[1:])
    return parent.split(".", 1)[0], parent
