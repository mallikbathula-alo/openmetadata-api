"""Bootstrap tag catalog support for LLM enrichment."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from schema_enrichment.text import compact, normalize_text, tokens

from .settings import LLMSchemaEnrichmentSettings


@dataclass(frozen=True)
class BootstrapTag:
    """A curated tag candidate that may or may not already exist in OpenMetadata."""

    fqn: str
    classification: str
    name: str
    description: str
    sensitivity: str = ""
    aliases: tuple[str, ...] = field(default_factory=tuple)
    column_name_patterns: tuple[str, ...] = field(default_factory=tuple)
    description_phrases: tuple[str, ...] = field(default_factory=tuple)
    retail_examples: tuple[str, ...] = field(default_factory=tuple)
    source_refs: tuple[str, ...] = field(default_factory=tuple)


def select_bootstrap_tag_candidates(
    table: dict[str, Any],
    settings: LLMSchemaEnrichmentSettings,
) -> list[dict[str, Any]]:
    """Select relevant curated tag candidates for a table context."""

    if not settings.bootstrap_tag_catalog_file:
        return []

    tags = load_bootstrap_tags(settings.bootstrap_tag_catalog_file)
    if not tags:
        return []

    table_parts = [
        table.get("fullyQualifiedName") or "",
        table.get("name") or "",
        table.get("description") or "",
    ]
    column_names = []
    column_descriptions = []
    for column in table.get("columns") or []:
        column_names.append(column.get("name") or "")
        column_descriptions.append(column.get("description") or "")

    table_text = " ".join(table_parts + column_names + column_descriptions)
    table_tokens = tokens(table_text)
    normalized_text = normalize_text(table_text)
    compact_column_names = {compact(name) for name in column_names if name}

    scored = []
    for tag in tags:
        score = _score_tag(tag, table_tokens, normalized_text, compact_column_names)
        if score <= 0:
            continue
        scored.append((score, tag))

    scored.sort(key=lambda item: (item[0], item[1].fqn), reverse=True)
    return [_candidate_dict(tag) for _, tag in scored[: settings.max_bootstrap_tag_candidates]]


@lru_cache(maxsize=8)
def load_bootstrap_tags(path: str) -> tuple[BootstrapTag, ...]:
    """Load curated bootstrap tags from JSON."""

    catalog_path = Path(path).expanduser()
    if not catalog_path.exists():
        return ()

    with catalog_path.open() as handle:
        data = json.load(handle)

    tags = []
    for classification in data.get("classifications", []):
        classification_name = classification.get("name") or ""
        if not classification_name:
            continue
        for raw_tag in classification.get("tags", []):
            name = raw_tag.get("name") or ""
            if not name:
                continue
            fqn = raw_tag.get("fqn") or f"{classification_name}.{name}"
            tags.append(
                BootstrapTag(
                    fqn=fqn,
                    classification=classification_name,
                    name=name,
                    description=raw_tag.get("description") or "",
                    sensitivity=raw_tag.get("sensitivity") or "",
                    aliases=tuple(raw_tag.get("aliases") or ()),
                    column_name_patterns=tuple(raw_tag.get("column_name_patterns") or ()),
                    description_phrases=tuple(raw_tag.get("description_phrases") or ()),
                    retail_examples=tuple(raw_tag.get("retail_examples") or ()),
                    source_refs=tuple(raw_tag.get("source_refs") or ()),
                )
            )
    return tuple(tags)


def _score_tag(
    tag: BootstrapTag,
    table_tokens: set[str],
    normalized_text: str,
    compact_column_names: set[str],
) -> float:
    score = 0.0
    label_tokens = tokens(" ".join([tag.name, tag.fqn, *tag.aliases]))
    if label_tokens:
        score += len(label_tokens & table_tokens) / len(label_tokens)

    for pattern in tag.column_name_patterns:
        compact_pattern = compact(pattern)
        if compact_pattern and any(compact_pattern == name or compact_pattern in name for name in compact_column_names):
            score += 2.0

    for phrase in tag.description_phrases:
        normalized_phrase = normalize_text(phrase)
        if normalized_phrase and normalized_phrase in normalized_text:
            score += 1.5

    if tag.sensitivity in {"sensitive", "special_category", "restricted", "restricted_payment"} and score > 0:
        score += 0.1
    return score


def _candidate_dict(tag: BootstrapTag) -> dict[str, Any]:
    return {
        "fqn": tag.fqn,
        "description": tag.description,
        "sensitivity": tag.sensitivity,
        "aliases": list(tag.aliases[:5]),
        "retail_examples": list(tag.retail_examples[:3]),
        "source_refs": list(tag.source_refs),
    }
