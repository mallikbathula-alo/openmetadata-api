"""Load metric definitions from local CSV files."""

from __future__ import annotations

import csv
from pathlib import Path

from .models import MetricCatalog, MetricDefinition


def csv_catalog_from_dir(csv_dir: str | Path) -> MetricCatalog:
    path = Path(csv_dir).expanduser()
    metrics: list[MetricDefinition] = []
    if not path.exists():
        return MetricCatalog()

    for csv_path in sorted(path.glob("*.csv")):
        metrics.extend(metrics_from_csv(csv_path))
    return MetricCatalog(metrics)


def metrics_from_csv(csv_path: str | Path) -> list[MetricDefinition]:
    path = Path(csv_path)
    metrics: list[MetricDefinition] = []
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            name = _csv_value(row, "name*") or _csv_value(row, "name")
            if not name:
                continue
            metrics.append(
                MetricDefinition(
                    name=name,
                    display_name=_csv_value(row, "displayName"),
                    description=_csv_value(row, "description"),
                    metric_type=_csv_value(row, "metricType"),
                    expression=_csv_value(row, "expression") or _csv_value(row, "metricExpression"),
                    source=f"csv:{path.name}",
                )
            )
    return metrics


def metric_from_api(data: dict) -> MetricDefinition:
    metric_expression = data.get("metricExpression")
    expression = data.get("expression") or ""
    if not expression and isinstance(metric_expression, dict):
        expression = metric_expression.get("code") or ""
    elif not expression and isinstance(metric_expression, str):
        expression = metric_expression

    return MetricDefinition(
        name=data.get("name") or "",
        display_name=data.get("displayName") or "",
        description=data.get("description") or "",
        metric_type=data.get("metricType") or data.get("type") or "",
        expression=expression,
        source="live",
    )


def _csv_value(row: dict[str, str], key: str) -> str:
    return (row.get(key) or "").strip()
