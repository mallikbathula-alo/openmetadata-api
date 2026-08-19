"""Models for standalone metric enrichment."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class MetricDefinition:
    """A metric definition loaded from CSV or OpenMetadata."""

    name: str
    display_name: str = ""
    description: str = ""
    metric_type: str = ""
    expression: str = ""
    source: str = "live"


class MetricCatalog:
    """Indexed metric definitions."""

    def __init__(self, metrics=()):
        self.metrics_by_name: dict[str, MetricDefinition] = {}
        for metric in metrics:
            if metric.name:
                self.metrics_by_name[metric.name] = metric

    @property
    def metrics(self) -> list[MetricDefinition]:
        return list(self.metrics_by_name.values())

    def summarize(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for metric in self.metrics:
            key = metric.metric_type or "unspecified"
            counts[key] = counts.get(key, 0) + 1
        return dict(sorted(counts.items()))

    def merge(self, other: "MetricCatalog") -> "MetricCatalog":
        merged = MetricCatalog(self.metrics)
        merged.metrics_by_name.update(other.metrics_by_name)
        return merged


@dataclass
class MetricProvisionSummary:
    """Counts from CSV metric provisioning."""

    enabled: bool
    dry_run: bool
    csv_metrics: int = 0
    metrics_created: int = 0
    metrics_existing: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "dry_run": self.dry_run,
            "csv_metrics": self.csv_metrics,
            "metrics_created": self.metrics_created,
            "metrics_existing": self.metrics_existing,
            "errors": self.errors,
        }
