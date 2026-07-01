"""Provision and delete OpenMetadata glossaries."""

from __future__ import annotations

from .models import GlossaryCatalog, GlossaryDeleteSummary, GlossaryProvisionSummary, GlossaryTerm
from .openmetadata import OpenMetadataGlossaryAccess


class GlossaryProvisioner:
    """Create missing OpenMetadata glossaries and glossary terms from CSV terms."""

    def __init__(self, om: OpenMetadataGlossaryAccess):
        self._om = om

    def ensure_catalog(self, catalog: GlossaryCatalog) -> GlossaryProvisionSummary:
        terms = _terms_with_parent_placeholders(catalog.terms)
        summary = GlossaryProvisionSummary(enabled=True, dry_run=False, csv_terms=len(catalog.terms))

        glossary_names = {
            term.glossary_fqn or term.fqn.split(".", 1)[0]
            for term in terms
            if term.fqn
        }
        glossary_names.update(catalog.glossaries_by_name)
        for glossary_name in glossary_names:
            try:
                if self._om.get_glossary(glossary_name):
                    summary.glossaries_existing += 1
                else:
                    self._om.create_glossary(catalog.glossaries_by_name.get(glossary_name) or glossary_name)
                    summary.glossaries_created += 1
            except Exception as exc:
                summary.errors.append({"asset": glossary_name, "error": str(exc)})

        for term in sorted(terms, key=lambda item: (len(item.fqn.split(".")), item.fqn)):
            try:
                if self._om.get_glossary_term(term.fqn):
                    summary.terms_existing += 1
                else:
                    self._om.create_glossary_term(term)
                    summary.terms_created += 1
            except Exception as exc:
                summary.errors.append({"asset": term.fqn, "error": str(exc)})

        return summary


class GlossaryDeleter:
    """Hard-delete glossaries recursively."""

    def __init__(self, om: OpenMetadataGlossaryAccess):
        self._om = om

    def delete_by_name(self, glossary_name: str, *, dry_run: bool) -> GlossaryDeleteSummary:
        current = self._om.get_glossary(glossary_name)
        requested = [glossary_name]
        if dry_run:
            return GlossaryDeleteSummary(dry_run=True, requested=requested)
        if not current:
            return GlossaryDeleteSummary(dry_run=False, requested=requested, not_found=requested)
        status = self._om.delete_glossary(current)
        if status == "deleted":
            return GlossaryDeleteSummary(dry_run=False, requested=requested, deleted=requested)
        return GlossaryDeleteSummary(dry_run=False, requested=requested, not_found=requested)

    def delete_all(self, *, dry_run: bool) -> GlossaryDeleteSummary:
        glossaries = self._om.list_glossaries()
        requested = [
            item.get("fullyQualifiedName") or item.get("name") or item.get("id") or ""
            for item in glossaries
            if item.get("fullyQualifiedName") or item.get("name") or item.get("id")
        ]
        summary = GlossaryDeleteSummary(dry_run=dry_run, requested=requested)
        if dry_run:
            return summary

        for glossary in glossaries:
            name = glossary.get("fullyQualifiedName") or glossary.get("name") or glossary.get("id") or ""
            try:
                status = self._om.delete_glossary(glossary)
                if status == "deleted":
                    summary.deleted.append(name)
                else:
                    summary.not_found.append(name)
            except Exception as exc:
                summary.errors.append({"asset": name, "error": str(exc)})
        return summary


def skipped_provision_summary(catalog: GlossaryCatalog, *, dry_run: bool) -> GlossaryProvisionSummary:
    return GlossaryProvisionSummary(enabled=True, dry_run=dry_run, csv_terms=len(catalog.terms))


def _terms_with_parent_placeholders(terms: list[GlossaryTerm]) -> list[GlossaryTerm]:
    term_by_fqn = {term.fqn: term for term in terms if term.fqn}
    for term in list(term_by_fqn.values()):
        parts = term.fqn.split(".")
        if len(parts) < 3:
            continue
        glossary_fqn = parts[0]
        for depth in range(2, len(parts)):
            fqn = ".".join(parts[:depth])
            if fqn in term_by_fqn:
                continue
            name = parts[depth - 1]
            parent_fqn = ".".join(parts[: depth - 1])
            if parent_fqn == glossary_fqn:
                parent_fqn = ""
            term_by_fqn[fqn] = GlossaryTerm(
                fqn=fqn,
                name=name,
                display_name=_display_name(name),
                description=f"Auto-created parent term for CSV glossary hierarchy: {fqn}",
                parent_fqn=parent_fqn,
                glossary_fqn=glossary_fqn,
                source="synthetic_parent",
            )
    return list(term_by_fqn.values())


def _display_name(value: str) -> str:
    return value.replace("_", " ").strip() or value
