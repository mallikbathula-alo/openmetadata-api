"""Provision OpenMetadata metrics."""

from __future__ import annotations

from .models import MetricCatalog, MetricProvisionSummary
from .openmetadata import OpenMetadataMetricAccess


class MetricProvisioner:
    """Create missing OpenMetadata metrics from CSV definitions."""

    def __init__(self, om: OpenMetadataMetricAccess):
        self._om = om

    def ensure_catalog(self, catalog: MetricCatalog) -> MetricProvisionSummary:
        summary = MetricProvisionSummary(enabled=True, dry_run=False, csv_metrics=len(catalog.metrics))
        for metric in catalog.metrics:
            try:
                if self._om.get_metric(metric.name):
                    summary.metrics_existing += 1
                else:
                    self._om.create_metric(metric)
                    summary.metrics_created += 1
            except Exception as exc:
                summary.errors.append({"asset": metric.name, "error": str(exc)})
        return summary


def skipped_provision_summary(catalog: MetricCatalog, *, dry_run: bool) -> MetricProvisionSummary:
    return MetricProvisionSummary(enabled=True, dry_run=dry_run, csv_metrics=len(catalog.metrics))
