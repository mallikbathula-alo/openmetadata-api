"""OpenMetadata API access used by the standalone schema enrichment runner."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

from src.config import AgentConfig
from src.http_client import NotFoundError, ProxyAwareClient, create_client
from src.logging_module import initialize_logger

from .glossary import GlossaryCatalog, glossary_term_from_api


class OpenMetadataAccess:
    """Small API wrapper around the existing proxy-aware client."""

    def __init__(self, client: ProxyAwareClient):
        self._client = client

    @property
    def client(self) -> ProxyAwareClient:
        return self._client

    @classmethod
    def from_env(cls) -> "OpenMetadataAccess":
        config = AgentConfig.load_from_env()
        config.logging.level = "ERROR"
        config.logging.format = "text"
        logger = initialize_logger(config.logging)
        return cls(create_client(config, logger))

    def close(self) -> None:
        self._client.close()

    def list_tables(
        self,
        limit: int = 100,
        fields: str = "columns,tags,owners,domains,dataProducts,dataModel,tableConstraints,joins",
    ) -> Iterator[dict[str, Any]]:
        after = None
        while True:
            params: dict[str, Any] = {"limit": limit, "fields": fields}
            if after:
                params["after"] = after
            response = self._client.get("/api/v1/tables", params=params)
            data = response.data or {}
            for table in data.get("data", []):
                yield table
            after = (data.get("paging") or {}).get("after")
            if not after:
                break

    def get_table(
        self,
        table_fqn: str,
        fields: str = "columns,tags,owners,domains,dataProducts,dataModel,tableConstraints,joins",
    ) -> dict[str, Any] | None:
        encoded_fqn = quote(table_fqn, safe="")
        try:
            response = self._client.get(f"/api/v1/tables/name/{encoded_fqn}", params={"fields": fields})
            return response.data
        except NotFoundError:
            return None

    def get_table_lineage(
        self,
        table_fqn: str,
        upstream_depth: int = 1,
        downstream_depth: int = 1,
    ) -> dict[str, Any] | None:
        encoded_fqn = quote(table_fqn, safe="")
        try:
            response = self._client.get(
                f"/api/v1/lineage/table/name/{encoded_fqn}",
                params={"upstreamDepth": upstream_depth, "downstreamDepth": downstream_depth},
            )
            return response.data
        except NotFoundError:
            return None

    def patch_table(self, table_fqn: str, operations: list[dict[str, Any]]) -> None:
        encoded_fqn = quote(table_fqn, safe="")
        self._client.patch(f"/api/v1/tables/name/{encoded_fqn}", json_data=operations)

    def load_live_glossary_catalog(self) -> GlossaryCatalog:
        terms = []
        after = None
        while True:
            params: dict[str, Any] = {"limit": 100, "fields": "children,tags,relatedTerms,reviewers"}
            if after:
                params["after"] = after
            response = self._client.get("/api/v1/glossaryTerms", params=params)
            data = response.data or {}
            terms.extend(glossary_term_from_api(item) for item in data.get("data", []))
            after = (data.get("paging") or {}).get("after")
            if not after:
                break
        return GlossaryCatalog(terms)

    def load_live_tags(self) -> set[str]:
        tags: set[str] = set()
        after = None
        while True:
            params: dict[str, Any] = {"limit": 100}
            if after:
                params["after"] = after
            response = self._client.get("/api/v1/tags", params=params)
            data = response.data or {}
            for item in data.get("data", []):
                fqn = item.get("fullyQualifiedName")
                if fqn:
                    tags.add(fqn)
            after = (data.get("paging") or {}).get("after")
            if not after:
                break
        return tags
