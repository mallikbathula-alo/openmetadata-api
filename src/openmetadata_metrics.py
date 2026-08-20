"""OpenMetadata Metric API wrapper.

Small helper to create, fetch, list, and patch Metric entities in OpenMetadata
using the shared `AgentConfig` and `ProxyAwareClient` from `src`.
"""

from __future__ import annotations

from typing import Any, Optional, List
from urllib.parse import quote

from .config import AgentConfig
from .http_client import create_client, ProxyAwareClient, NotFoundError
from .logging_module import initialize_logger


class OpenMetadataMetricAccess:
    """Wrapper for basic Metric CRUD operations."""

    def __init__(self, client: ProxyAwareClient):
        self._client = client

    @classmethod
    def from_env(cls) -> "OpenMetadataMetricAccess":
        config = AgentConfig.load_from_env()
        config.logging.level = "ERROR"
        config.logging.format = "text"
        logger = initialize_logger(config.logging)
        return cls(create_client(config, logger))

    def list_metrics(self) -> List[dict[str, Any]]:
        metrics: List[dict[str, Any]] = []
        after = None
        while True:
            params = {"limit": 100}
            if after:
                params["after"] = after
            response = self._client.get("/api/v1/metrics", params=params)
            data = response.data or {}
            metrics.extend(data.get("data", []))
            after = (data.get("paging") or {}).get("after")
            if not after:
                break
        return metrics

    def get_metric(self, name: str) -> Optional[dict[str, Any]]:
        try:
            response = self._client.get(f"/api/v1/metrics/name/{quote(name, safe='')}")
            return response.data if response and response.is_success else None
        except NotFoundError:
            return None

    def create_metric(self, metric_body: dict[str, Any]) -> dict[str, Any]:
        response = self._client.post("/api/v1/metrics", json_data=metric_body)
        return response.data or {}

    def patch_metric(self, name: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
        encoded = quote(name, safe="")
        response = self._client.patch(f"/api/v1/metrics/name/{encoded}", json_data=operations)
        return response.data or {}

    def close(self) -> None:
        self._client.close()
