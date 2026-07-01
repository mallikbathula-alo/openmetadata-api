"""ThoughtSpot TML parsing utilities."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from .models import DataModelLineage, SourceTableRef, TMLDocument

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only without optional dependency
    yaml = None


GUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SQL_TABLE_REF_RE = re.compile(
    r"\b(?:from|join)\s+("
    r"(?:\"[^\"]+\"|`[^`]+`|\[[^\]]+\]|[A-Za-z_][\w$]*)"
    r"(?:\.(?:\"[^\"]+\"|`[^`]+`|\[[^\]]+\]|[A-Za-z_][\w$]*)){1,2}"
    r")",
    re.IGNORECASE,
)


def parse_tml_document(edoc: str | dict[str, Any] | list[Any] | None) -> dict[str, Any]:
    """Parse ThoughtSpot TML exported as JSON or YAML."""

    if isinstance(edoc, dict):
        return edoc
    if isinstance(edoc, list):
        return {"items": edoc}
    if not edoc:
        return {}
    if not isinstance(edoc, str):
        return {}

    try:
        parsed = json.loads(edoc)
    except json.JSONDecodeError:
        if yaml is None:
            return {}
        parsed = yaml.safe_load(edoc)
    if isinstance(parsed, dict):
        return parsed
    if isinstance(parsed, list):
        return {"items": parsed}
    return {}


def extract_liveboard_data_model_ids(document: dict[str, Any]) -> list[str]:
    """Extract worksheet/model identifiers referenced by a Liveboard TML document."""

    identifiers: list[str] = []
    for table in _tables_from_answers(document):
        for value in _candidate_identifier_values(table):
            for identifier in _identifiers_from_value(value):
                _append_unique(identifiers, identifier)
    if identifiers:
        return identifiers

    # Fallback for shape drift: scan common data-source keys only.
    for node in _walk_dicts(document):
        for key, value in node.items():
            if _is_data_model_key(key):
                for identifier in _identifiers_from_value(value):
                    _append_unique(identifiers, identifier)
    return identifiers


def extract_data_model_lineage(tml: TMLDocument, fallback_host: str | None = None) -> DataModelLineage:
    """Extract upstream source tables and data-model columns from worksheet/model TML."""

    columns = extract_columns(tml.document)
    source_tables = extract_source_tables(tml.document)
    source_url = None
    if fallback_host and tml.identifier:
        source_url = f"{fallback_host.rstrip('/')}/#/data/tables/{tml.identifier}"
    return DataModelLineage(
        identifier=tml.identifier,
        name=tml.name or tml.identifier,
        columns=columns or [{"name": "unknown", "dataType": "UNKNOWN"}],
        source_tables=source_tables,
        source_url=source_url,
    )


def extract_source_tables(document: dict[str, Any]) -> list[SourceTableRef]:
    """Extract database table references from a ThoughtSpot worksheet/model document."""

    refs: list[SourceTableRef] = []
    for node in _walk_dicts(document):
        ref = _source_ref_from_structured_table(node)
        if ref:
            _append_ref_unique(refs, ref)

        fqn = node.get("fqn") or node.get("fullyQualifiedName")
        if isinstance(fqn, str):
            ref = source_ref_from_fqn(fqn)
            if ref:
                _append_ref_unique(refs, ref)

        sql_query = node.get("sql_query") or node.get("sql")
        if isinstance(sql_query, str):
            for ref in source_refs_from_sql(sql_query):
                _append_ref_unique(refs, ref)
    return refs


def source_refs_from_sql(sql_query: str) -> list[SourceTableRef]:
    """Extract schema-qualified table refs from SQL FROM/JOIN clauses."""

    refs: list[SourceTableRef] = []
    for match in SQL_TABLE_REF_RE.finditer(sql_query):
        ref = source_ref_from_fqn(match.group(1))
        if ref:
            _append_ref_unique(refs, ref)
    return refs


def extract_model_table_refs(document: dict[str, Any]) -> list[str]:
    """Extract referenced logical-table identifiers from a model TML document."""

    refs: list[str] = []
    model = document.get("model") if isinstance(document, dict) else None
    raw_tables = model.get("model_tables") if isinstance(model, dict) else None
    if not isinstance(raw_tables, list):
        return refs
    for table in raw_tables:
        if not isinstance(table, dict):
            continue
        value = table.get("fqn") or table.get("identifier") or table.get("id") or table.get("name")
        if isinstance(value, str) and value.strip():
            _append_unique(refs, value.strip())
    return refs


def extract_columns(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract data-model columns in OpenMetadata column shape."""

    columns: list[dict[str, Any]] = []
    for node in _walk_dicts(document):
        raw_columns = node.get("columns") or node.get("worksheet_columns") or node.get("model_columns")
        if not isinstance(raw_columns, list):
            continue
        for raw_column in raw_columns:
            if not isinstance(raw_column, dict):
                continue
            name = raw_column.get("name") or raw_column.get("column_name") or raw_column.get("id")
            if not name:
                continue
            column = {
                "name": str(name),
                "dataType": _normalize_data_type(
                    raw_column.get("dataType")
                    or raw_column.get("data_type")
                    or raw_column.get("type")
                    or raw_column.get("column_type")
                ),
            }
            description = raw_column.get("description")
            if description:
                column["description"] = str(description)
            _append_column_unique(columns, column)
    return columns


def source_ref_from_fqn(value: str) -> SourceTableRef | None:
    """Convert a ThoughtSpot source table FQN into a SourceTableRef."""

    cleaned = value.strip()
    if not cleaned or GUID_RE.fullmatch(cleaned):
        return None
    if GUID_RE.search(cleaned):
        # Liveboard worksheet refs often contain GUIDs; they are not DB tables.
        return None
    parts = [part.strip('"[] ') for part in cleaned.split(".") if part.strip('"[] ')]
    if not parts:
        return None
    if len(parts) >= 4:
        return SourceTableRef(
            raw=cleaned,
            connection=".".join(parts[:-3]),
            database=parts[-3],
            schema=parts[-2],
            table=parts[-1],
        )
    if len(parts) == 3:
        return SourceTableRef(raw=cleaned, database=parts[0], schema=parts[1], table=parts[2])
    if len(parts) == 2:
        return SourceTableRef(raw=cleaned, schema=parts[0], table=parts[1])
    return SourceTableRef(raw=cleaned, table=parts[0])


def candidate_table_fqns(
    ref: SourceTableRef,
    db_service_prefixes: Iterable[str],
    schema_aliases: dict[str, str] | None = None,
) -> list[str]:
    """Build OpenMetadata table FQN candidates for a ThoughtSpot table reference."""

    candidates: list[str] = []
    raw = ref.raw.strip()
    prefixes = [prefix.strip(". ") for prefix in db_service_prefixes if prefix.strip(". ")]
    schemas = [ref.schema] if ref.schema else []
    if ref.schema and schema_aliases and schema_aliases.get(ref.schema):
        schemas.append(schema_aliases[ref.schema])

    for prefix in prefixes:
        prefix_parts = prefix.split(".")
        if raw.startswith(f"{prefix}."):
            _append_unique(candidates, raw)
        if ref.database and ref.schema:
            for schema in schemas:
                _append_unique(candidates, ".".join([prefix, ref.database, schema, ref.table]))
        elif ref.schema:
            for schema in schemas:
                if len(prefix_parts) >= 2:
                    _append_unique(candidates, ".".join([prefix, schema, ref.table]))
                else:
                    _append_unique(candidates, ".".join([prefix, schema, ref.table]))
        else:
            _append_unique(candidates, ".".join([prefix, ref.table]))

    if not prefixes:
        _append_unique(candidates, raw)
    return candidates


def _tables_from_answers(document: dict[str, Any]) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    for node in _walk_dicts(document):
        answer = node.get("answer")
        if isinstance(answer, dict):
            raw_tables = answer.get("tables") or answer.get("data_sources")
            if isinstance(raw_tables, list):
                tables.extend(item for item in raw_tables if isinstance(item, dict))
        if node.get("answer_id") or node.get("answer"):
            raw_tables = node.get("tables")
            if isinstance(raw_tables, list):
                tables.extend(item for item in raw_tables if isinstance(item, dict))
    return tables


def _candidate_identifier_values(node: dict[str, Any]) -> list[Any]:
    return [
        node.get("id"),
        node.get("identifier"),
        node.get("guid"),
        node.get("fqn"),
        node.get("name"),
        node.get("data_source_id"),
        node.get("data_source_identifier"),
    ]


def _identifiers_from_value(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        return [item for item in _candidate_identifier_values(value) if isinstance(item, str)]
    if not isinstance(value, str):
        return []
    guid_matches = GUID_RE.findall(value)
    if guid_matches:
        return guid_matches
    stripped = value.strip()
    return [stripped] if stripped else []


def _is_data_model_key(key: str) -> bool:
    normalized = key.lower()
    return normalized in {
        "worksheet_id",
        "logical_table_id",
        "data_source_id",
        "data_source_identifier",
        "table_id",
        "table_guid",
    }


def _source_ref_from_structured_table(node: dict[str, Any]) -> SourceTableRef | None:
    table = node.get("db_table") or node.get("table_name") or node.get("physical_table_name")
    database = node.get("db") or node.get("database") or node.get("database_name")
    schema = node.get("schema") or node.get("schema_name")
    connection = node.get("connection") or node.get("connection_name")
    if not table:
        return None
    raw_parts = [str(item) for item in (connection, database, schema, table) if item]
    return SourceTableRef(
        raw=".".join(raw_parts) if raw_parts else str(table),
        connection=str(connection) if connection else None,
        database=str(database) if database else None,
        schema=str(schema) if schema else None,
        table=str(table),
    )


def _walk_dicts(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _normalize_data_type(value: Any) -> str:
    if not value:
        return "UNKNOWN"
    normalized = re.sub(r"[^A-Za-z0-9_]", "", str(value)).upper()
    mapping = {
        "BOOL": "BOOLEAN",
        "BOOLEAN": "BOOLEAN",
        "CHARACTER": "CHAR",
        "INTEGER": "INT",
        "INT64": "BIGINT",
        "FLOAT64": "DOUBLE",
        "DOUBLEPRECISION": "DOUBLE",
        "STR": "STRING",
    }
    return mapping.get(normalized, normalized or "UNKNOWN")


def _append_unique(values: list[str], value: str) -> None:
    if value and value not in values:
        values.append(value)


def _append_ref_unique(values: list[SourceTableRef], value: SourceTableRef) -> None:
    key = (value.connection, value.database, value.schema, value.table)
    if key not in {(item.connection, item.database, item.schema, item.table) for item in values}:
        values.append(value)


def _append_column_unique(values: list[dict[str, Any]], value: dict[str, Any]) -> None:
    names = {(item.get("name") or "").lower() for item in values}
    if (value.get("name") or "").lower() not in names:
        values.append(value)
