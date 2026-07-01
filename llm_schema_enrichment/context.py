"""Build compact table context and candidate labels for LLM calls."""

from __future__ import annotations

from typing import Any

from schema_enrichment.glossary import GlossaryCatalog, GlossaryTerm
from schema_enrichment.markdown_parser import extract_column_docs
from schema_enrichment.text import compact
from schema_enrichment.text import normalize_text, tokens

from .settings import LLMSchemaEnrichmentSettings
from .policy import sensitivity_hints_for_context
from .tag_catalog import select_bootstrap_tag_candidates


def _truncate(value: str | None, limit: int) -> str:
    if not value:
        return ""
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 3] + "..."


def _existing_labels(column: dict[str, Any]) -> list[str]:
    labels = []
    for tag in column.get("tags") or []:
        fqn = tag.get("tagFQN")
        if fqn:
            labels.append(fqn)
    return labels


def _refs(items: list[dict[str, Any]] | None) -> list[str]:
    refs = []
    for item in items or []:
        value = item.get("fullyQualifiedName") or item.get("displayName") or item.get("name")
        if value:
            refs.append(value)
    return refs


def _extract_sql_context(value: Any, max_chars: int) -> str:
    snippets: list[str] = []
    seen: set[str] = set()

    def walk(item: Any, key_path: str = "") -> None:
        if sum(len(snippet) for snippet in snippets) >= max_chars:
            return
        if isinstance(item, dict):
            for key, child in item.items():
                walk(child, f"{key_path}.{key}" if key_path else str(key))
            return
        if isinstance(item, list):
            for index, child in enumerate(item[:20]):
                walk(child, f"{key_path}[{index}]")
            return
        if not isinstance(item, str) or not item.strip():
            return

        key_norm = key_path.lower()
        text = item.strip()
        text_norm = normalize_text(text)
        is_sql_key = any(token in key_norm for token in ("sql", "query", "statement", "definition"))
        looks_like_sql = "select " in text_norm and " from " in text_norm
        if not is_sql_key and not looks_like_sql:
            return

        snippet = _truncate(text, max(400, min(2500, max_chars)))
        if snippet in seen:
            return
        seen.add(snippet)
        snippets.append(f"{key_path}: {snippet}" if key_path else snippet)

    walk(value)
    return _truncate("\n\n".join(snippets), max_chars)


def _lineage_context(lineage: dict[str, Any] | None, target_fqn: str, max_chars: int) -> dict[str, Any]:
    if not lineage:
        return {"upstream": [], "downstream": [], "sql_context": ""}

    nodes_by_id = {}
    for node in lineage.get("nodes") or []:
        node_id = node.get("id")
        if node_id:
            nodes_by_id[node_id] = node

    target_id = ((lineage.get("entity") or {}).get("id")) or ""

    def node_summary(node_id: str) -> dict[str, Any]:
        node = nodes_by_id.get(node_id) or {}
        data_model = node.get("dataModel") or {}
        return {
            "fqn": node.get("fullyQualifiedName") or node.get("name") or node_id,
            "type": node.get("type") or node.get("entityType") or "",
            "description": _truncate(node.get("description"), 360),
            "domains": _refs(node.get("domains")),
            "data_products": _refs(node.get("dataProducts")),
            "tags": _existing_labels(node),
            "dbt_path": data_model.get("path") or "",
            "dbt_upstream": data_model.get("upstream") or [],
        }

    upstream = []
    downstream = []
    sql_snippets: list[str] = []
    seen_sql: set[str] = set()

    for edge in lineage.get("upstreamEdges") or []:
        from_entity = edge.get("fromEntity") or ""
        to_entity = edge.get("toEntity") or ""
        if target_id and to_entity != target_id:
            continue
        upstream.append(node_summary(from_entity))
        sql = ((edge.get("lineageDetails") or {}).get("sqlQuery") or "").strip()
        if sql and sql not in seen_sql:
            seen_sql.add(sql)
            sql_snippets.append(f"upstream {from_entity}: {_truncate(sql, 1600)}")

    for edge in lineage.get("downstreamEdges") or []:
        from_entity = edge.get("fromEntity") or ""
        to_entity = edge.get("toEntity") or ""
        if target_id and from_entity != target_id:
            continue
        downstream.append(node_summary(to_entity))
        sql = ((edge.get("lineageDetails") or {}).get("sqlQuery") or "").strip()
        if sql and sql not in seen_sql:
            seen_sql.add(sql)
            sql_snippets.append(f"downstream {to_entity}: {_truncate(sql, 1200)}")

    if not upstream and not downstream:
        # Some OM responses include node ids only indirectly. Keep a compact fallback.
        for node in lineage.get("nodes") or []:
            node_fqn = node.get("fullyQualifiedName") or ""
            if node_fqn and node_fqn != target_fqn:
                upstream.append(node_summary(node.get("id") or node_fqn))
                if len(upstream) >= 8:
                    break

    return {
        "upstream": upstream[:10],
        "downstream": downstream[:10],
        "sql_context": _truncate("\n\n".join(sql_snippets), max_chars),
    }


def _candidate_term_score(term: GlossaryTerm, text_tokens: set[str]) -> float:
    label_tokens = set()
    for label in term.labels():
        label_tokens |= tokens(label)
    if not label_tokens:
        return 0.0
    return len(label_tokens & text_tokens) / len(label_tokens)


def select_candidate_terms(
    catalog: GlossaryCatalog,
    table: dict[str, Any],
    settings: LLMSchemaEnrichmentSettings,
) -> list[dict[str, str]]:
    text = table.get("fullyQualifiedName") or ""
    text += " " + (table.get("description") or "")
    for column in table.get("columns") or []:
        text += f" {column.get('name') or ''} {column.get('description') or ''}"
    text_tokens = tokens(text)

    scored = []
    for term in catalog.terms:
        score = _candidate_term_score(term, text_tokens)
        if score <= 0:
            continue
        scored.append((score, term))

    scored.sort(key=lambda item: (item[0], item[1].fqn.count("."), -len(item[1].fqn)), reverse=True)
    candidates = []
    for _, term in scored[: settings.max_candidate_glossary_terms]:
        candidates.append(
            {
                "fqn": term.fqn,
                "name": term.display_name or term.name,
                "description": _truncate(term.description, 180),
            }
        )
    return candidates


def select_candidate_tags(
    available_tags: set[str],
    table: dict[str, Any],
    settings: LLMSchemaEnrichmentSettings,
) -> list[str]:
    text = normalize_text(
        " ".join(
            [
                table.get("fullyQualifiedName") or "",
                table.get("description") or "",
                " ".join((column.get("name") or "") for column in table.get("columns") or []),
                " ".join((column.get("description") or "") for column in table.get("columns") or []),
            ]
        )
    )
    text_tokens = tokens(text)

    scored = []
    for tag_fqn in available_tags:
        if (
            not settings.allow_new_mutually_exclusive_tags
            and _classification_name(tag_fqn).lower()
            in {item.lower() for item in settings.mutually_exclusive_tag_classifications}
        ):
            continue
        tag_tokens = tokens(tag_fqn)
        if not tag_tokens:
            continue
        score = len(tag_tokens & text_tokens) / len(tag_tokens)
        if score > 0:
            scored.append((score, tag_fqn))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [tag for _, tag in scored[: settings.max_candidate_tags]]


def _classification_name(tag_fqn: str) -> str:
    return tag_fqn.split(".", 1)[0] if "." in tag_fqn else tag_fqn


def build_table_context(
    table: dict[str, Any],
    catalog: GlossaryCatalog,
    available_tags: set[str],
    settings: LLMSchemaEnrichmentSettings,
) -> dict[str, Any]:
    table_description = table.get("description") or ""
    parsed_docs = extract_column_docs(table_description)
    dbt_doc_by_name = {compact(doc.name): doc for doc in parsed_docs}
    data_model = table.get("dataModel") or {}
    columns = []
    for column in table.get("columns") or []:
        column_name = column.get("name") or ""
        dbt_doc = dbt_doc_by_name.get(compact(column_name))
        columns.append(
            {
                "name": column_name,
                "type": column.get("dataTypeDisplay") or column.get("dataType") or "",
                "description": _truncate(column.get("description"), settings.max_column_description_chars),
                "dbt_doc": {
                    "name": dbt_doc.name,
                    "type": dbt_doc.data_type,
                    "description": _truncate(dbt_doc.description, settings.max_column_description_chars),
                    "section": dbt_doc.section or "",
                }
                if dbt_doc
                else None,
                "existing_labels": _existing_labels(column),
            }
        )

    sql_context = _extract_sql_context(table, settings.max_sql_context_chars)
    lineage_context = _lineage_context(
        table.get("_lineage"),
        table.get("fullyQualifiedName") or "",
        settings.max_sql_context_chars,
    )
    bootstrap_tag_candidates = select_bootstrap_tag_candidates(table, settings)
    if not settings.create_missing_tags:
        bootstrap_tag_candidates = [
            tag for tag in bootstrap_tag_candidates if tag.get("fqn") in available_tags
        ]
    return {
        "table": {
            "fqn": table.get("fullyQualifiedName") or "",
            "name": table.get("name") or "",
            "description": _truncate(table_description, settings.max_table_description_chars),
            "dbt_docs": _truncate(table_description, settings.max_dbt_docs_chars),
            "dbt_model": {
                "path": data_model.get("path") or "",
                "model_type": data_model.get("modelType") or "",
                "resource_type": data_model.get("resourceType") or "",
                "project": data_model.get("dbtSourceProject") or "",
                "upstream": data_model.get("upstream") or [],
            },
            "sql_context": _truncate(
                "\n\n".join(
                    item
                    for item in [
                        sql_context,
                        _truncate(data_model.get("rawSql"), settings.max_sql_context_chars),
                        _truncate(data_model.get("sql"), settings.max_sql_context_chars),
                    ]
                    if item
                ),
                settings.max_sql_context_chars,
            ),
            "lineage": lineage_context,
            "domains": _refs(table.get("domains")),
            "data_products": _refs(table.get("dataProducts")),
            "existing_labels": _existing_labels(table),
        },
        "columns": columns,
        "existing_glossary_candidates": select_candidate_terms(catalog, table, settings),
        "existing_tag_candidates": select_candidate_tags(available_tags, table, settings),
        "bootstrap_tag_candidates": bootstrap_tag_candidates,
        "limits": {
            "max_glossary_terms_per_column": settings.max_glossary_terms_per_column,
            "max_tags_per_column": settings.max_tags_per_column,
            "min_confidence": settings.min_confidence,
        },
        "creation_policy": {
            "create_missing_glossary_terms": settings.create_missing_glossary_terms,
            "default_glossary": settings.default_glossary,
            "create_missing_tags": settings.create_missing_tags,
            "default_classification": settings.default_classification,
        },
        "sensitivity_hints": sensitivity_hints_for_context(table, settings, available_tags),
    }
