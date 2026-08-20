"""Tests for standalone metrics enrichment."""

from metrics_enrichment.csv_loader import csv_catalog_from_dir
from metrics_enrichment.models import MetricCatalog, MetricDefinition
from metrics_enrichment.openmetadata import OpenMetadataMetricAccess
from metrics_enrichment.runner import MetricsEnrichmentRunner
from metrics_enrichment.service import MetricProvisioner
from metrics_enrichment.settings import MetricsEnrichmentSettings


class FakeOpenMetadataMetric:
    def __init__(self):
        self.metrics = {}

    def close(self):
        pass

    def list_metrics(self):
        return list(self.metrics.values())

    def load_live_catalog(self):
        return MetricCatalog(
            [
                MetricDefinition(
                    name=item.get("name") or "",
                    display_name=item.get("displayName") or "",
                    description=item.get("description") or "",
                    metric_type=item.get("metricType") or "",
                    expression=item.get("expression") or "",
                    source="live",
                )
                for item in self.metrics.values()
            ]
        )

    def get_metric(self, name):
        return self.metrics.get(name)

    def create_metric(self, metric):
        self.metrics[metric.name] = {
            "name": metric.name,
            "displayName": metric.display_name,
            "description": metric.description,
            "metricType": metric.metric_type,
            "expression": metric.expression,
        }


def test_metrics_csv_rows_are_loaded(tmp_path):
    csv_path = tmp_path / "metrics.csv"
    csv_path.write_text(
        "name*,displayName,description,metricType,expression\n"
        'orders_count,Orders Count,"Daily orders",COUNT,COUNT(*)\n'
    )

    catalog = csv_catalog_from_dir(tmp_path)

    assert len(catalog.metrics) == 1
    assert catalog.metrics[0].name == "orders_count"
    assert catalog.metrics[0].metric_type == "COUNT"


def test_metric_provisioner_creates_missing_metrics():
    catalog = MetricCatalog(
        [
            MetricDefinition(
                name="orders_count",
                display_name="Orders Count",
                description="Daily orders",
                metric_type="COUNT",
                expression="COUNT(*)",
                source="csv:test.csv",
            )
        ]
    )
    om = FakeOpenMetadataMetric()

    summary = MetricProvisioner(om).ensure_catalog(catalog)

    assert summary.metrics_created == 1
    assert summary.metrics_existing == 0
    assert "orders_count" in om.metrics


def test_metrics_runner_summarize_merges_csv_and_live(tmp_path):
    csv_path = tmp_path / "metrics.csv"
    csv_path.write_text(
        "name*,displayName,description,metricType,expression\n"
        'orders_count,Orders Count,"Daily orders",COUNT,COUNT(*)\n'
    )

    om = FakeOpenMetadataMetric()
    om.metrics["revenue_amount"] = {
        "name": "revenue_amount",
        "displayName": "Revenue Amount",
        "description": "Daily revenue",
        "metricType": "SUM",
        "expression": "SUM(amount)",
    }

    settings = MetricsEnrichmentSettings(metrics_csv_dir=str(tmp_path), dry_run=True)
    runner = MetricsEnrichmentRunner(settings, om=om)
    summary = runner.summarize()

    assert summary["csv_metrics_by_type"] == {"COUNT": 1}
    assert summary["live_metrics_by_type"] == {"SUM": 1}
    assert summary["merged_metrics_by_type"] == {"COUNT": 1, "SUM": 1}


def test_create_metric_uses_metric_expression_payload():
    class FakeClient:
        def __init__(self):
            self.path = ""
            self.payload = {}

        def post(self, path, json_data):
            self.path = path
            self.payload = json_data

    client = FakeClient()
    access = OpenMetadataMetricAccess(client)

    access.create_metric(
        MetricDefinition(
            name="gross_sales",
            display_name="Gross Sales",
            description="Total gross sales",
            metric_type="SUM",
            expression="SUM(gross_sales)",
        )
    )

    assert client.path == "/api/v1/metrics"
    assert client.payload["metricType"] == "SUM"
    assert client.payload["metricExpression"] == {"code": "SUM(gross_sales)", "language": "SQL"}
