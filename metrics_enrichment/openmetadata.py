"""OpenMetadata metric API wrapper."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from src.config import AgentConfig
from src.http_client import NotFoundError, ProxyAwareClient, create_client
from src.logging_module import initialize_logger

from .csv_loader import metric_from_api
from .models import MetricCatalog, MetricDefinition


class OpenMetadataMetricAccess:
    """Small API wrapper for metric-specific operations."""

    def __init__(self, client: ProxyAwareClient):
        self._client = client

    @classmethod
    def from_env(cls) -> "OpenMetadataMetricAccess":
        config = AgentConfig.load_from_env()
        config.logging.level = "ERROR"
        config.logging.format = "text"
        logger = initialize_logger(config.logging)
        return cls(create_client(config, logger))

    def close(self) -> None:
        self._client.close()

    def list_metrics(self) -> list[dict[str, Any]]:
        metrics: list[dict[str, Any]] = []
        after = None
        while True:
            params: dict[str, Any] = {"limit": 100}
            if after:
                params["after"] = after
            response = self._client.get("/api/v1/metrics", params=params)
            data = response.data or {}
            metrics.extend(data.get("data", []))
            after = (data.get("paging") or {}).get("after")
            if not after:
                break
        return metrics

    def get_metric(self, name: str) -> dict[str, Any] | None:
        try:
            response = self._client.get(f"/api/v1/metrics/name/{quote(name, safe='')}")
            return response.data if response and response.is_success else None
        except NotFoundError:
            return None

    def load_live_catalog(self) -> MetricCatalog:
        return MetricCatalog(metric_from_api(item) for item in self.list_metrics())

    def create_metric(self, metric: MetricDefinition) -> None:
        payload: dict[str, Any] = {
            "name": metric.name,
            "displayName": metric.display_name or metric.name,
            "description": metric.description or f"Auto-provisioned metric from local CSV import: {metric.name}",
        }
        if metric.metric_type:
            payload["metricType"] = metric.metric_type
        if metric.expression:
            payload["metricExpression"] = {
                "code": metric.expression,
                "language": "SQL",
            }
        self._client.post("/api/v1/metrics", json_data=payload)
