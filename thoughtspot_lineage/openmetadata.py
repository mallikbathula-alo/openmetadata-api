"""OpenMetadata REST access for ThoughtSpot lineage ingestion."""

from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import quote

from src.config import AgentConfig
from src.http_client import NotFoundError, ProxyAwareClient, create_client
from src.logging_module import initialize_logger


class OpenMetadataLineageAccess:
    """Small API wrapper around the repo's proxy-aware OpenMetadata client."""

    def __init__(self, client: ProxyAwareClient):
        self._client = client

    @classmethod
    def from_env(cls) -> "OpenMetadataLineageAccess":
        config = AgentConfig.load_from_env()
        config.logging.level = "ERROR"
        config.logging.format = "text"
        logger = initialize_logger(config.logging)
        return cls(create_client(config, logger))

    def close(self) -> None:
        self._client.close()

    def get_table(self, table_fqn: str) -> dict[str, Any] | None:
        return self._get_by_name("tables", table_fqn, fields="columns,tags,owners,domains")

    def get_dashboard_service(self, service_name: str) -> dict[str, Any] | None:
        return self._get_by_name("services/dashboardServices", service_name)

    def ensure_dashboard_service(
        self,
        *,
        service_name: str,
        display_name: str,
        description: str,
        dry_run: bool,
        refresh_existing: bool,
    ) -> tuple[dict[str, Any] | None, bool]:
        current = self.get_dashboard_service(service_name)
        if current and not refresh_existing:
            return current, False
        if dry_run:
            return current, current is None or refresh_existing
        response = self._client.put(
            "/api/v1/services/dashboardServices",
            json_data={
                "name": service_name,
                "displayName": display_name,
                "serviceType": "ThoughtSpot",
                "description": description,
            },
        )
        return response.data, True

    def get_dashboard(self, dashboard_fqn: str) -> dict[str, Any] | None:
        return self._get_by_name("dashboards", dashboard_fqn, fields="owners,tags,charts,dataModels,domains")

    def ensure_dashboard(
        self,
        *,
        service_name: str,
        dashboard_name: str,
        display_name: str,
        description: str | None,
        source_url: str | None,
        data_model_fqns: list[str],
        dry_run: bool,
        refresh_existing: bool,
    ) -> tuple[dict[str, Any] | None, bool]:
        dashboard_fqn = f"{service_name}.{dashboard_name}"
        current = self.get_dashboard(dashboard_fqn)
        if current and not refresh_existing:
            return current, False
        if dry_run:
            return current, current is None or refresh_existing
        body: dict[str, Any] = {
            "name": dashboard_name,
            "displayName": display_name,
            "dashboardType": "Dashboard",
            "service": service_name,
            "sourceHash": _source_hash("dashboard", dashboard_fqn, source_url or ""),
        }
        if description:
            body["description"] = description
        if source_url:
            body["sourceUrl"] = source_url
        if data_model_fqns:
            body["dataModels"] = data_model_fqns
        response = self._client.put("/api/v1/dashboards", json_data=body)
        return response.data, True

    def get_dashboard_data_model(self, data_model_fqn: str) -> dict[str, Any] | None:
        return self._get_by_name("dashboard/datamodels", data_model_fqn, fields="owners,tags,columns,domains")

    def ensure_dashboard_data_model(
        self,
        *,
        service_name: str,
        data_model_name: str,
        display_name: str,
        description: str | None,
        source_url: str | None,
        columns: list[dict[str, Any]],
        dry_run: bool,
        refresh_existing: bool,
    ) -> tuple[dict[str, Any] | None, bool]:
        data_model_fqn = f"{service_name}.{data_model_name}"
        current = self.get_dashboard_data_model(data_model_fqn)
        if current and not refresh_existing:
            return current, False
        if dry_run:
            return current, current is None or refresh_existing
        body: dict[str, Any] = {
            "name": data_model_name,
            "displayName": display_name,
            "service": service_name,
            "serviceType": "ThoughtSpot",
            "dataModelType": "ThoughtSpotDataModel",
            "columns": columns or [{"name": "unknown", "dataType": "UNKNOWN"}],
            "sourceHash": _source_hash("dashboardDataModel", data_model_fqn, source_url or ""),
        }
        if description:
            body["description"] = description
        if source_url:
            body["sourceUrl"] = source_url
        response = self._client.put("/api/v1/dashboard/datamodels", json_data=body)
        return response.data, True

    def add_lineage(
        self,
        *,
        from_entity_id: str,
        from_entity_type: str,
        to_entity_id: str,
        to_entity_type: str,
        description: str,
    ) -> None:
        self._client.put(
            "/api/v1/lineage",
            json_data={
                "edge": {
                    "fromEntity": {"id": from_entity_id, "type": from_entity_type},
                    "toEntity": {"id": to_entity_id, "type": to_entity_type},
                    "description": description,
                }
            },
        )

    def _get_by_name(self, route: str, fqn: str, fields: str | None = None) -> dict[str, Any] | None:
        encoded_fqn = quote(fqn, safe="")
        params = {"fields": fields} if fields else None
        try:
            response = self._client.get(f"/api/v1/{route}/name/{encoded_fqn}", params=params)
            return response.data
        except NotFoundError:
            return None


def _source_hash(*parts: str) -> str:
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()

