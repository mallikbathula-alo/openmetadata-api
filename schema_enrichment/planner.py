"""Build OpenMetadata JSON Patch plans from parsed DBT column docs."""

from __future__ import annotations

from typing import Any

from .glossary import GlossaryCatalog
from .markdown_parser import extract_column_docs
from .matcher import GlossaryMatcher, TagMatcher
from .models import ColumnDoc, ColumnPlan, MatchCandidate, TablePlan
from .settings import SchemaEnrichmentSettings
from .text import compact, normalize_text


def _patch_add(path: str, value: Any) -> dict[str, Any]:
    return {"op": "add", "path": path, "value": value}


def _label(tag_fqn: str, source: str, label_type: str) -> dict[str, str]:
    return {
        "tagFQN": tag_fqn,
        "labelType": label_type,
        "state": "Confirmed",
        "source": source,
    }


class SchemaEnrichmentPlanner:
    """Create patch operations for a single table."""

    def __init__(
        self,
        glossary_catalog: GlossaryCatalog,
        available_tags: set[str],
        settings: SchemaEnrichmentSettings,
    ):
        self._settings = settings
        self._glossary_matcher = GlossaryMatcher(glossary_catalog, settings)
        self._tag_matcher = TagMatcher(available_tags, settings)

    def plan_table(self, table: dict[str, Any]) -> TablePlan:
        table_fqn = table.get("fullyQualifiedName") or table.get("name") or ""
        docs = extract_column_docs(table.get("description"))
        if not docs:
            return TablePlan(table_fqn=table_fqn, parsed_columns=0, matched_columns=0, skipped_reason="no_column_descriptions")

        doc_by_name = {compact(doc.name): doc for doc in docs}
        matched_doc_keys: set[str] = set()
        table_plan = TablePlan(table_fqn=table_fqn, parsed_columns=len(docs), matched_columns=0)

        for index, column in enumerate(table.get("columns") or []):
            column_name = column.get("name") or ""
            doc = doc_by_name.get(compact(column_name))
            if not doc:
                continue

            matched_doc_keys.add(compact(doc.name))
            column_plan = self._plan_column(index, column, doc)
            table_plan.column_plans.append(column_plan)
            table_plan.operations.extend(column_plan.operations)

        table_plan.matched_columns = len(matched_doc_keys)
        table_plan.unmatched_doc_columns = [doc.name for doc in docs if compact(doc.name) not in matched_doc_keys]
        return table_plan

    def _plan_column(self, index: int, column: dict[str, Any], doc: ColumnDoc) -> ColumnPlan:
        operations: list[dict[str, Any]] = []
        existing_description = column.get("description") or ""
        if doc.description and (self._settings.overwrite_column_descriptions or not existing_description.strip()):
            operations.append(_patch_add(f"/columns/{index}/description", doc.description))

        if self._settings.update_column_type_display and doc.data_type:
            existing_type_display = column.get("dataTypeDisplay") or column.get("dataType") or ""
            if normalize_text(existing_type_display) != normalize_text(doc.data_type):
                operations.append(_patch_add(f"/columns/{index}/dataTypeDisplay", doc.data_type))

        glossary_matches = self._glossary_matcher.match_column(doc)
        tag_matches = self._tag_matcher.match_column(doc, glossary_matches)
        tag_ops = self._tag_operations(index, column, glossary_matches, tag_matches)
        operations.extend(tag_ops)

        return ColumnPlan(
            column_name=column.get("name") or doc.name,
            column_index=index,
            doc=doc,
            glossary_terms=glossary_matches,
            tags=tag_matches,
            operations=operations,
        )

    def _tag_operations(
        self,
        index: int,
        column: dict[str, Any],
        glossary_matches: list[MatchCandidate],
        tag_matches: list[str],
    ) -> list[dict[str, Any]]:
        existing_tags = column.get("tags")
        current_labels = list(existing_tags or [])
        existing_fqns = {(label.get("tagFQN") or "").lower() for label in current_labels}

        labels_to_add: list[dict[str, str]] = []
        for match in glossary_matches:
            if match.term.fqn.lower() not in existing_fqns:
                labels_to_add.append(_label(match.term.fqn, "Glossary", self._settings.label_type))
                existing_fqns.add(match.term.fqn.lower())

        for tag_fqn in tag_matches:
            if tag_fqn.lower() not in existing_fqns:
                labels_to_add.append(_label(tag_fqn, "Classification", self._settings.label_type))
                existing_fqns.add(tag_fqn.lower())

        if not labels_to_add:
            return []

        if not current_labels:
            return [_patch_add(f"/columns/{index}/tags", labels_to_add)]

        return [_patch_add(f"/columns/{index}/tags/-", label) for label in labels_to_add]

