"""Settings for standalone glossary enrichment."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


DEFAULT_CONFIG_PATH = Path("config/glossary_enrichment.json")


def _parse_bool(value: str | bool | None, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class GlossaryEnrichmentSettings:
    """Config loaded from JSON and environment variables."""

    glossary_csv_dir: str = "~/Downloads/glossaries"
    default_glossary_name: str = ""
    dry_run: bool = True

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> "GlossaryEnrichmentSettings":
        load_dotenv()
        path = Path(config_path or os.getenv("GLOSSARY_ENRICH_CONFIG") or DEFAULT_CONFIG_PATH)
        data: dict[str, Any] = {}
        if path.exists():
            with path.open() as handle:
                data = json.load(handle)
        settings = cls(**{key: value for key, value in data.items() if key in cls.__dataclass_fields__})
        settings.glossary_csv_dir = os.getenv("GLOSSARY_ENRICH_CSV_DIR", settings.glossary_csv_dir)
        settings.default_glossary_name = os.getenv("GLOSSARY_ENRICH_DEFAULT_GLOSSARY", settings.default_glossary_name)
        settings.dry_run = _parse_bool(os.getenv("GLOSSARY_ENRICH_DRY_RUN"), settings.dry_run)
        return settings
