"""Load glossary terms from local CSV files."""

from __future__ import annotations

import csv
from pathlib import Path

from .models import GlossaryCatalog, GlossaryDefinition, GlossaryTerm


def csv_catalog_from_dir(csv_dir: str | Path) -> GlossaryCatalog:
    path = Path(csv_dir).expanduser()
    terms: list[GlossaryTerm] = []
    glossaries: list[GlossaryDefinition] = []
    if not path.exists():
        return GlossaryCatalog()

    for csv_path in sorted(path.glob("*.csv")):
        file_terms, file_glossaries = _entries_from_csv(csv_path)
        terms.extend(file_terms)
        glossaries.extend(file_glossaries)
    return GlossaryCatalog(terms, glossaries)


def terms_from_csv(csv_path: str | Path) -> list[GlossaryTerm]:
    terms, _ = _entries_from_csv(csv_path)
    return terms


def _entries_from_csv(csv_path: str | Path) -> tuple[list[GlossaryTerm], list[GlossaryDefinition]]:
    path = Path(csv_path)
    terms: list[GlossaryTerm] = []
    glossaries: list[GlossaryDefinition] = []
    stem = path.stem
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            name = _csv_value(row, "name*") or _csv_value(row, "name")
            if not name:
                continue

            if stem == "Governance_Parents":
                glossaries.append(
                    GlossaryDefinition(
                        name=name,
                        display_name=_csv_value(row, "displayName"),
                        description=_csv_value(row, "description"),
                        source=f"csv:{path.name}",
                    )
                )
                continue

            parent = _csv_value(row, "parent")
            if not parent:
                continue
            glossary_fqn, parent_fqn = _normalize_parent(parent)
            fqn = f"{parent_fqn or glossary_fqn}.{name}"

            terms.append(
                GlossaryTerm(
                    fqn=fqn,
                    name=name,
                    display_name=_csv_value(row, "displayName"),
                    description=_csv_value(row, "description"),
                    synonyms=_parse_synonyms(_csv_value(row, "synonyms")),
                    owner=_csv_value(row, "owner"),
                    reviewers=_parse_entity_refs(_csv_value(row, "reviewers")),
                    parent_fqn=parent_fqn,
                    glossary_fqn=glossary_fqn,
                    source=f"csv:{path.name}",
                )
            )
    return terms, glossaries


def glossary_term_from_api(data: dict) -> GlossaryTerm:
    parent = data.get("parent") or {}
    glossary = data.get("glossary") or {}
    synonyms = data.get("synonyms") or []
    if isinstance(synonyms, str):
        parsed_synonyms = _parse_synonyms(synonyms)
    else:
        parsed_synonyms = tuple(str(item) for item in synonyms if item)

    owner = _entity_ref_to_csv(data.get("owner") or {})
    reviewers_data = data.get("reviewers") or []
    reviewers = tuple(
        value
        for value in (_entity_ref_to_csv(item) for item in reviewers_data)
        if value
    )

    return GlossaryTerm(
        fqn=data.get("fullyQualifiedName") or data.get("name") or "",
        name=data.get("name") or "",
        display_name=data.get("displayName") or "",
        description=data.get("description") or "",
        synonyms=parsed_synonyms,
        owner=owner,
        reviewers=reviewers,
        parent_fqn=parent.get("fullyQualifiedName") or "",
        glossary_fqn=glossary.get("fullyQualifiedName") or "",
        source="live",
    )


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


def _parse_entity_refs(value: str) -> tuple[str, ...]:
    if not value:
        return ()
    refs = []
    for chunk in value.replace(";", ",").split(","):
        chunk = chunk.strip()
        if chunk:
            refs.append(chunk)
    return tuple(refs)


def _entity_ref_to_csv(value: dict) -> str:
    if not value:
        return ""
    ref_type = (value.get("type") or "").strip()
    ref_name = (value.get("name") or value.get("fullyQualifiedName") or "").strip()
    if not ref_name:
        return ""
    if ref_type:
        return f"{ref_type}:{ref_name}"
    return ref_name


def _normalize_parent(parent: str) -> tuple[str, str]:
    if parent.startswith("Governance."):
        parts = parent.split(".")
        if len(parts) == 2:
            return parts[1], ""
        return parts[1], ".".join(parts[1:])
    return parent.split(".", 1)[0], parent
