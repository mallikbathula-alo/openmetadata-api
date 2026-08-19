"""Settings for standalone metric enrichment."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


DEFAULT_CONFIG_PATH = Path("config/metrics_enrichment.json")


def _parse_bool(value: str | bool | None, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class MetricsEnrichmentSettings:
    """Config loaded from JSON and environment variables."""

    metrics_csv_dir: str = "~/Downloads/metrics"
    dry_run: bool = True

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> "MetricsEnrichmentSettings":
        load_dotenv()
        path = Path(config_path or os.getenv("METRICS_ENRICH_CONFIG") or DEFAULT_CONFIG_PATH)
        data: dict[str, Any] = {}
        if path.exists():
            with path.open() as handle:
                data = json.load(handle)
        settings = cls(**{key: value for key, value in data.items() if key in cls.__dataclass_fields__})
        settings.metrics_csv_dir = os.getenv("METRICS_ENRICH_CSV_DIR", settings.metrics_csv_dir)
        settings.dry_run = _parse_bool(os.getenv("METRICS_ENRICH_DRY_RUN"), settings.dry_run)
        return settings
