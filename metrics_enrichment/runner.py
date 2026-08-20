"""Runner for standalone metric enrichment operations."""

from __future__ import annotations

import json
from typing import Any

from .csv_loader import csv_catalog_from_dir
from .openmetadata import OpenMetadataMetricAccess
from .service import MetricProvisioner, skipped_provision_summary
from .settings import MetricsEnrichmentSettings


class MetricsEnrichmentRunner:
    """Coordinates CSV loading and metric provisioning."""

    def __init__(self, settings: MetricsEnrichmentSettings, om: OpenMetadataMetricAccess | None = None):
        self._settings = settings
        self._om = om or OpenMetadataMetricAccess.from_env()

    def close(self) -> None:
        self._om.close()

    def summarize(self) -> dict[str, Any]:
        csv_catalog = csv_catalog_from_dir(self._settings.metrics_csv_dir)
        live_catalog = self._om.load_live_catalog()
        return {
            "csv_metrics_by_type": csv_catalog.summarize(),
            "live_metrics_by_type": live_catalog.summarize(),
            "merged_metrics_by_type": csv_catalog.merge(live_catalog).summarize(),
        }

    def provision(self) -> dict[str, Any]:
        csv_catalog = csv_catalog_from_dir(self._settings.metrics_csv_dir)
        if self._settings.dry_run:
            return skipped_provision_summary(csv_catalog, dry_run=True).to_dict()
        return MetricProvisioner(self._om).ensure_catalog(csv_catalog).to_dict()


def print_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, indent=2))
