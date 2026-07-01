"""Deterministic guardrails for LLM schema enrichment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from schema_enrichment.markdown_parser import extract_column_docs
from schema_enrichment.text import compact, normalize_text, tokens

from .models import LLMColumnAction, LLMTagAction, LLMTableResult
from .settings import LLMSchemaEnrichmentSettings


@dataclass(frozen=True)
class SensitiveColumnHint:
    """A high-confidence deterministic sensitive-data signal."""

    column_name: str
    tag_fqn: str
    description: str
    tag_description: str
    reason: str


def detect_sensitive_column(
    table: dict[str, Any],
    column: dict[str, Any],
    dbt_doc_description: str,
    settings: LLMSchemaEnrichmentSettings,
    available_tags: set[str] | None = None,
) -> SensitiveColumnHint | None:
    """Return a sensitive-data hint for direct identifiers such as email."""

    if not settings.enable_sensitive_data_fallbacks:
        return None

    column_name = column.get("name") or ""
    column_description = column.get("description") or ""
    name_tokens = tokens(column_name)
    compact_name = compact(column_name)
    combined_text = " ".join(
        [
            column_name,
            column_description,
            dbt_doc_description,
            table.get("fullyQualifiedName") or "",
            table.get("name") or "",
        ]
    )
    combined_normalized = normalize_text(combined_text)
    combined_tokens = tokens(combined_text)

    for rule in settings.sensitive_column_rules:
        rule_name_tokens = {compact(item) for item in rule.get("name_tokens", []) if item}
        if rule_name_tokens and not (
            compact_name in rule_name_tokens
            or any(token in name_tokens for token in rule_name_tokens)
            or any(token in compact_name for token in rule_name_tokens if len(token) >= 4)
        ):
            phrase_match = any(
                normalize_text(phrase) in combined_normalized for phrase in rule.get("description_phrases", [])
            )
            if not phrase_match:
                continue

        excluded_tokens = {compact(item) for item in rule.get("exclude_tokens", []) if item}
        if excluded_tokens and name_tokens & excluded_tokens:
            continue

        tag_fqn = _select_rule_tag(rule, settings, available_tags)
        if not tag_fqn:
            continue

        description = _rule_description(rule, combined_tokens)
        return SensitiveColumnHint(
            column_name=column_name,
            tag_fqn=tag_fqn,
            description=description,
            tag_description=rule.get("tag_description") or description,
            reason=rule.get("reason") or "column matches a sensitive-data rule",
        )

    return None


def apply_sensitive_data_fallbacks(
    table: dict[str, Any],
    result: LLMTableResult,
    settings: LLMSchemaEnrichmentSettings,
    available_tags: set[str] | None = None,
) -> list[SensitiveColumnHint]:
    """Make obvious sensitive columns resilient to model omissions."""

    if not settings.enable_sensitive_data_fallbacks:
        return []

    parsed_docs = extract_column_docs(table.get("description"))
    docs_by_name = {compact(doc.name): doc for doc in parsed_docs}
    actions_by_name = {compact(action.name): action for action in result.columns if action.name}
    hints: list[SensitiveColumnHint] = []

    for column in table.get("columns") or []:
        column_name = column.get("name") or ""
        dbt_doc = docs_by_name.get(compact(column_name))
        hint = detect_sensitive_column(
            table,
            column,
            dbt_doc.description if dbt_doc else "",
            settings,
            available_tags,
        )
        if not hint:
            continue

        hints.append(hint)
        action = actions_by_name.get(compact(column_name))
        if not action:
            action = LLMColumnAction(name=column_name)
            result.columns.append(action)
            actions_by_name[compact(column_name)] = action

        if settings.update_column_descriptions and not action.description and not (column.get("description") or "").strip():
            action.description = hint.description

        action.tags = _upsert_tag(action.tags, hint)

    if (
        hints
        and settings.update_table_description
        and not result.table.description
        and not (table.get("description") or "").strip()
    ):
        result.table.description = _table_description(table, hints)

    return hints


def apply_blank_description_fallbacks(
    table: dict[str, Any],
    result: LLMTableResult,
    settings: LLMSchemaEnrichmentSettings,
) -> list[str]:
    """Fill blank columns with conservative name-based descriptions.

    This is intentionally narrow: it only acts on columns that still have no
    current description and no LLM/sensitive fallback description.
    """

    if not settings.enable_blank_description_fallbacks or not settings.update_column_descriptions:
        return []

    actions_by_name = {compact(action.name): action for action in result.columns if action.name}
    updated_columns: list[str] = []

    for column in table.get("columns") or []:
        column_name = column.get("name") or ""
        if not column_name or (column.get("description") or "").strip():
            continue

        action = actions_by_name.get(compact(column_name))
        if action and action.description:
            continue

        description = fallback_column_description(table, column)
        if not description:
            continue

        if not action:
            action = LLMColumnAction(name=column_name)
            result.columns.append(action)
            actions_by_name[compact(column_name)] = action
        action.description = description
        updated_columns.append(column_name)

    return updated_columns


def fallback_column_description(table: dict[str, Any], column: dict[str, Any]) -> str:
    """Return a conservative description from table and column names."""

    column_name = column.get("name") or ""
    if not column_name:
        return ""

    table_label = _table_label(table)
    phrase = _humanize_identifier(column_name)
    token_set = tokens(column_name)
    compact_name = compact(column_name)
    data_type = normalize_text(column.get("dataTypeDisplay") or column.get("dataType") or "")

    if not phrase:
        return ""

    if compact_name in {"id", "key", "uniquekey"} or "id" in token_set or "key" in token_set:
        return f"{phrase} identifier associated with the {table_label} record."

    if "date" in token_set or compact_name.endswith("date") or compact_name.endswith("dt"):
        return f"Date associated with the {table_label} record."

    if "day" in token_set:
        return f"Day associated with the {table_label} record."

    if "hour" in token_set:
        return f"Hour of day associated with the {table_label} record."

    if (
        "time" in token_set
        or "timestamp" in token_set
        or compact_name.endswith("ts")
        or "timestamp" in data_type
    ):
        return f"Timestamp associated with the {table_label} record."

    if "email" in token_set:
        return f"Email address associated with the {table_label} record."

    if "phone" in token_set:
        return f"Phone number associated with the {table_label} record."

    if compact_name in {"zip", "zipcode", "postalcode"} or "zip" in token_set:
        return f"Postal or ZIP code associated with the {table_label} record."

    if "country" in token_set:
        return f"Country associated with the {table_label} record."

    if "state" in token_set:
        return f"State or status value associated with the {table_label} record."

    if "region" in token_set:
        return f"Region associated with the {table_label} record."

    if "currency" in token_set:
        return f"Currency code used for monetary values in the {table_label} record."

    if _has_any(token_set, {"revenue", "sales", "cost", "price", "discount", "duty", "duties", "tax", "value"}):
        return f"{phrase} amount for the {table_label} record."

    if _has_any(token_set, {"qty", "quantity", "count", "orders", "sessions", "traffic", "units"}):
        return f"{phrase} metric for the {table_label} record."

    if _has_any(token_set, {"rate", "pct", "percent", "percentage", "cvr", "fill"}):
        return f"{phrase} metric for the {table_label} record."

    if compact_name.startswith("is") or _has_any(token_set, {"flag", "indicator"}):
        return f"Flag indicating {phrase} for the {table_label} record."

    if _has_any(token_set, {"status", "state", "type", "category", "tier", "model", "source", "platform"}):
        return f"{phrase} classification or status for the {table_label} record."

    if _has_any(token_set, {"title", "name", "description"}):
        return f"{phrase} text value associated with the {table_label} record."

    if "boolean" in data_type:
        return f"Flag indicating {phrase} for the {table_label} record."

    if _has_any(set(data_type.split()), {"int", "integer", "bigint", "double", "float", "decimal", "numeric"}):
        return f"{phrase} numeric value for the {table_label} record."

    return f"{phrase} value associated with the {table_label} record."


def sensitivity_hints_for_context(
    table: dict[str, Any],
    settings: LLMSchemaEnrichmentSettings,
    available_tags: set[str] | None = None,
) -> list[dict[str, str]]:
    """Build compact hints that reinforce the LLM prompt without adding many tokens."""

    parsed_docs = extract_column_docs(table.get("description"))
    docs_by_name = {compact(doc.name): doc for doc in parsed_docs}
    hints = []
    for column in table.get("columns") or []:
        column_name = column.get("name") or ""
        dbt_doc = docs_by_name.get(compact(column_name))
        hint = detect_sensitive_column(
            table,
            column,
            dbt_doc.description if dbt_doc else "",
            settings,
            available_tags,
        )
        if hint:
            hints.append(
                {
                    "column": hint.column_name,
                    "tag_fqn": hint.tag_fqn,
                    "reason": hint.reason,
                }
            )
    return hints


def _table_label(table: dict[str, Any]) -> str:
    name = table.get("name") or (table.get("fullyQualifiedName") or "").split(".")[-1] or "table"
    return _humanize_identifier(name)


def _humanize_identifier(value: str) -> str:
    normalized = normalize_text(value)
    if not normalized:
        return ""
    replacements = {
        "alo": "ALO",
        "bopis": "BOPIS",
        "bo": "backorder",
        "bq": "BigQuery",
        "cvr": "conversion rate",
        "dt": "date",
        "eu": "EU",
        "fdm4": "FDM4",
        "ga": "Google Analytics",
        "ga3": "Google Analytics 3",
        "ga4": "Google Analytics 4",
        "gwp": "gift with purchase",
        "id": "ID",
        "oms": "OMS",
        "pct": "percentage",
        "plp": "product listing page",
        "pdp": "product detail page",
        "qty": "quantity",
        "sdd": "same-day delivery",
        "sfs": "ship from store",
        "sku": "SKU",
        "sts": "ship to store",
        "usd": "USD",
    }
    return " ".join(replacements.get(part, part) for part in normalized.split())


def _has_any(values: set[str], candidates: set[str]) -> bool:
    return bool(values & candidates)


def _select_rule_tag(
    rule: dict[str, Any],
    settings: LLMSchemaEnrichmentSettings,
    available_tags: set[str] | None,
) -> str:
    candidates = [
        item
        for item in [rule.get("tag_fqn"), *(rule.get("fallback_tag_fqns") or [])]
        if item
    ]
    if settings.create_missing_tags or available_tags is None:
        return candidates[0] if candidates else ""
    available_by_lower = {tag.lower(): tag for tag in available_tags}
    for candidate in candidates:
        existing = available_by_lower.get(candidate.lower())
        if existing:
            return existing
    return ""


def _rule_description(rule: dict[str, Any], combined_tokens: set[str]) -> str:
    if "hashed" in combined_tokens or "hash" in combined_tokens or "sha" in combined_tokens:
        return rule.get("hashed_description") or rule.get("description") or ""
    if "encrypted" in combined_tokens or "encrypt" in combined_tokens:
        return rule.get("encrypted_description") or rule.get("description") or ""
    return rule.get("description") or ""


def _upsert_tag(tags: list[LLMTagAction], hint: SensitiveColumnHint) -> list[LLMTagAction]:
    fallback_tag = LLMTagAction(
        fqn=hint.tag_fqn,
        confidence=0.99,
        reason=hint.reason,
        description=hint.tag_description,
    )
    updated: list[LLMTagAction] = []
    replaced = False
    for tag in tags:
        if tag.fqn.lower() == hint.tag_fqn.lower():
            updated.append(fallback_tag if tag.confidence < fallback_tag.confidence else tag)
            replaced = True
        else:
            updated.append(tag)
    if not replaced:
        updated.append(fallback_tag)
    return updated


def _table_description(table: dict[str, Any], hints: list[SensitiveColumnHint]) -> str:
    table_name = table.get("name") or table.get("fullyQualifiedName") or "Table"
    if any("encrypted" in normalize_text(hint.description) for hint in hints):
        return f"{table_name} contains encrypted sensitive identifiers for downstream use."
    if any("hashed" in normalize_text(hint.description) for hint in hints):
        return f"{table_name} contains hashed sensitive identifiers for downstream use."
    return f"{table_name} contains sensitive identifiers for downstream use."
