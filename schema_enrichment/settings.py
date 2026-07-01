"""Configuration for the standalone schema enrichment runner."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


DEFAULT_CONFIG_PATH = Path("config/schema_enrichment.json")


def _parse_bool(value: str | bool | None, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class SchemaEnrichmentSettings:
    """Settings loaded from JSON plus optional environment overrides."""

    glossary_csv_dir: str = "~/Downloads/glossaries"
    min_glossary_score: float = 0.72
    max_glossary_terms_per_column: int = 3
    max_tags_per_column: int = 4
    overwrite_column_descriptions: bool = False
    update_column_type_display: bool = True
    label_type: str = "Automated"
    dry_run: bool = True
    concurrency: int = 1
    audit_file: str = "logs/schema_enrichment_audit.jsonl"
    table_progress_log_file: str = "logs/schema_enrichment_tables.log"
    skip_completed: bool = True
    preferred_glossary_prefixes: list[str] = field(default_factory=list)
    tag_rules: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> "SchemaEnrichmentSettings":
        load_dotenv()
        path = Path(config_path or os.getenv("SCHEMA_ENRICH_CONFIG") or DEFAULT_CONFIG_PATH)
        data: dict[str, Any] = {}
        if path.exists():
            with path.open() as handle:
                data = json.load(handle)

        settings = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        settings.glossary_csv_dir = os.getenv("SCHEMA_ENRICH_GLOSSARY_CSV_DIR", settings.glossary_csv_dir)
        settings.min_glossary_score = float(
            os.getenv("SCHEMA_ENRICH_MIN_GLOSSARY_SCORE", settings.min_glossary_score)
        )
        settings.max_glossary_terms_per_column = int(
            os.getenv("SCHEMA_ENRICH_MAX_GLOSSARY_TERMS", settings.max_glossary_terms_per_column)
        )
        settings.max_tags_per_column = int(os.getenv("SCHEMA_ENRICH_MAX_TAGS", settings.max_tags_per_column))
        settings.concurrency = max(1, int(os.getenv("SCHEMA_ENRICH_CONCURRENCY", settings.concurrency)))
        settings.audit_file = os.getenv("SCHEMA_ENRICH_AUDIT_FILE", settings.audit_file)
        settings.table_progress_log_file = os.getenv(
            "SCHEMA_ENRICH_TABLE_PROGRESS_LOG_FILE",
            settings.table_progress_log_file,
        )
        settings.skip_completed = _parse_bool(os.getenv("SCHEMA_ENRICH_SKIP_COMPLETED"), settings.skip_completed)
        settings.overwrite_column_descriptions = _parse_bool(
            os.getenv("SCHEMA_ENRICH_OVERWRITE_DESCRIPTIONS"),
            settings.overwrite_column_descriptions,
        )
        settings.update_column_type_display = _parse_bool(
            os.getenv("SCHEMA_ENRICH_UPDATE_TYPES"),
            settings.update_column_type_display,
        )
        settings.dry_run = _parse_bool(os.getenv("SCHEMA_ENRICH_DRY_RUN"), settings.dry_run)
        return settings
