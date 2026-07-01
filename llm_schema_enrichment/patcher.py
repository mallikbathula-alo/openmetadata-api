"""Provision and patch LLM-recommended glossary terms and tags."""

from __future__ import annotations

from typing import Any

from src.asset_provisioner import AssetProvisioner

from schema_enrichment.text import compact
from schema_enrichment.text import normalize_text

from .models import LLMColumnAction, LLMTableAction
from .settings import LLMSchemaEnrichmentSettings


def _label(tag_fqn: str, source: str) -> dict[str, str]:
    return {
        "tagFQN": tag_fqn,
        "labelType": "Automated",
        "state": "Confirmed",
        "source": source,
    }


class LLMSchemaPatcher:
    """Turn LLM recommendations into OpenMetadata patch operations."""

    def __init__(
        self,
        provisioner: AssetProvisioner,
        settings: LLMSchemaEnrichmentSettings,
        existing_glossary_fqns: set[str],
        existing_tag_fqns: set[str],
    ):
        self._provisioner = provisioner
        self._settings = settings
        self._existing_glossary_fqns = set(existing_glossary_fqns)
        self._existing_tag_fqns = set(existing_tag_fqns)

    def build_operations(
        self,
        table: dict[str, Any],
        table_action: LLMTableAction,
        column_actions: list[LLMColumnAction],
        *,
        dry_run: bool,
    ) -> tuple[list[dict[str, Any]], int]:
        column_indices_by_name: dict[str, list[int]] = {}
        for index, column in enumerate(table.get("columns") or []):
            column_key = compact(column.get("name") or "")
            if column_key:
                column_indices_by_name.setdefault(column_key, []).append(index)
        columns_by_index = {index: column for index, column in enumerate(table.get("columns") or [])}
        actions_by_name = {compact(action.name): action for action in column_actions if action.name}

        operations: list[dict[str, Any]] = []
        operations.extend(self._table_operations(table, table_action, dry_run=dry_run))
        matched_columns = 0
        for key, action in actions_by_name.items():
            indexes = column_indices_by_name.get(key)
            if not indexes:
                continue
            for index in indexes:
                column = columns_by_index[index]
                column_operations: list[dict[str, Any]] = []
                if self._settings.update_column_descriptions and action.description:
                    current_description = column.get("description") or ""
                    if (self._settings.overwrite_descriptions or not current_description.strip()) and normalize_text(
                        current_description
                    ) != normalize_text(action.description):
                        column_operations.append(
                            {"op": "add", "path": f"/columns/{index}/description", "value": action.description}
                        )
                labels = self._resolve_labels(action, dry_run=dry_run)
                column_operations.extend(
                    _label_operations(
                        f"/columns/{index}/tags",
                        column.get("tags") or [],
                        labels,
                        self._settings.mutually_exclusive_tag_classifications,
                        self._settings.allow_new_mutually_exclusive_tags,
                    )
                )
                if not column_operations:
                    continue
                matched_columns += 1
                operations.extend(column_operations)

        return operations, matched_columns

    def _table_operations(
        self,
        table: dict[str, Any],
        action: LLMTableAction,
        *,
        dry_run: bool,
    ) -> list[dict[str, Any]]:
        operations: list[dict[str, Any]] = []
        if self._settings.update_table_description and action.description:
            current_description = table.get("description") or ""
            if (self._settings.overwrite_descriptions or not current_description.strip()) and normalize_text(
                current_description
            ) != normalize_text(action.description):
                operations.append({"op": "add", "path": "/description", "value": action.description})

        labels = self._resolve_labels(action, dry_run=dry_run)
        operations.extend(
            _label_operations(
                "/tags",
                table.get("tags") or [],
                labels,
                self._settings.mutually_exclusive_tag_classifications,
                self._settings.allow_new_mutually_exclusive_tags,
            )
        )
        return operations

    def _resolve_labels(self, action: LLMColumnAction, *, dry_run: bool) -> list[dict[str, str]]:
        labels: list[dict[str, str]] = []
        glossary_terms = sorted(action.glossary_terms, key=lambda item: item.confidence, reverse=True)
        for term in glossary_terms[: self._settings.max_glossary_terms_per_column]:
            if term.confidence < self._settings.min_confidence:
                continue
            fqn = term.fqn
            if self._is_reserved_label_prefix(fqn):
                continue
            if fqn not in self._existing_glossary_fqns:
                if not self._settings.create_missing_glossary_terms:
                    continue
                if not dry_run:
                    result = self._provisioner.ensure_glossary_term_exists(
                        fqn,
                        term_description=term.description or term.reason,
                        default_glossary=self._settings.default_glossary,
                    )
                    if not result.success:
                        continue
                    fqn = result.fqn
                self._existing_glossary_fqns.add(fqn)
            labels.append(_label(fqn, "Glossary"))

        tags = sorted(action.tags, key=lambda item: item.confidence, reverse=True)
        for tag in tags[: self._settings.max_tags_per_column]:
            if tag.confidence < self._settings.min_confidence:
                continue
            fqn = tag.fqn
            if self._is_reserved_label_prefix(fqn):
                continue
            if fqn not in self._existing_tag_fqns:
                if not self._settings.create_missing_tags:
                    continue
                if not dry_run:
                    result = self._provisioner.ensure_tag_exists(
                        fqn,
                        tag_description=tag.description or tag.reason,
                        default_classification=self._settings.default_classification,
                    )
                    if not result.success:
                        continue
                    fqn = result.fqn
                self._existing_tag_fqns.add(fqn)
            labels.append(_label(fqn, "Classification"))
        return labels

    def _is_reserved_label_prefix(self, fqn: str) -> bool:
        if self._settings.allow_new_mutually_exclusive_tags:
            return False
        prefix = _classification_name(fqn).lower()
        return prefix in {item.lower() for item in self._settings.mutually_exclusive_tag_classifications}


def _label_operations(
    path: str,
    existing: list[dict[str, Any]],
    labels: list[dict[str, str]],
    mutually_exclusive_classifications: list[str],
    allow_new_mutually_exclusive_tags: bool,
) -> list[dict[str, Any]]:
    seen_fqns = {(label.get("tagFQN") or "").lower() for label in existing}
    mutual_classifications = {item.lower() for item in mutually_exclusive_classifications}
    used_mutual_classifications = {
        _classification_name(label.get("tagFQN") or "").lower()
        for label in existing
        if _classification_name(label.get("tagFQN") or "").lower() in mutual_classifications
    }
    labels_to_add = []
    for label in labels:
        tag_fqn = (label.get("tagFQN") or "").lower()
        if not tag_fqn or tag_fqn in seen_fqns:
            continue
        classification = _classification_name(label["tagFQN"]).lower()
        if classification in mutual_classifications and not allow_new_mutually_exclusive_tags:
            continue
        if classification in used_mutual_classifications:
            continue
        if classification in mutual_classifications:
            used_mutual_classifications.add(classification)
        labels_to_add.append(label)
        seen_fqns.add(tag_fqn)
    if not labels_to_add:
        return []
    if not existing:
        return [{"op": "add", "path": path, "value": labels_to_add}]
    return [{"op": "add", "path": f"{path}/-", "value": label} for label in labels_to_add]


def _classification_name(tag_fqn: str) -> str:
    return tag_fqn.split(".", 1)[0] if "." in tag_fqn else tag_fqn
