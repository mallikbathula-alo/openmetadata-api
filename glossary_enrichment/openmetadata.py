"""OpenMetadata glossary API wrapper."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from src.config import AgentConfig
from src.http_client import NotFoundError, ProxyAwareClient, create_client
from src.logging_module import initialize_logger

from .csv_loader import glossary_term_from_api
from .models import GlossaryCatalog, GlossaryDefinition, GlossaryTerm


class OpenMetadataGlossaryAccess:
    """Small API wrapper for glossary-specific operations."""

    def __init__(self, client: ProxyAwareClient):
        self._client = client

    @property
    def client(self) -> ProxyAwareClient:
        return self._client

    @classmethod
    def from_env(cls) -> "OpenMetadataGlossaryAccess":
        config = AgentConfig.load_from_env()
        config.logging.level = "ERROR"
        config.logging.format = "text"
        logger = initialize_logger(config.logging)
        return cls(create_client(config, logger))

    def close(self) -> None:
        self._client.close()

    def list_glossaries(self) -> list[dict[str, Any]]:
        glossaries: list[dict[str, Any]] = []
        after = None
        while True:
            params: dict[str, Any] = {"limit": 100}
            if after:
                params["after"] = after
            response = self._client.get("/api/v1/glossaries", params=params)
            data = response.data or {}
            glossaries.extend(data.get("data", []))
            after = (data.get("paging") or {}).get("after")
            if not after:
                break
        return glossaries

    def get_glossary(self, fqn: str) -> dict[str, Any] | None:
        try:
            response = self._client.get(f"/api/v1/glossaries/name/{quote(fqn, safe='')}")
            return response.data if response and response.is_success else None
        except NotFoundError:
            return None

    def get_glossary_term(self, fqn: str) -> dict[str, Any] | None:
        try:
            response = self._client.get(f"/api/v1/glossaryTerms/name/{quote(fqn, safe='')}")
            return response.data if response and response.is_success else None
        except NotFoundError:
            return None

    def load_live_catalog(self) -> GlossaryCatalog:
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

    def create_glossary(self, glossary: GlossaryDefinition | str) -> None:
        if isinstance(glossary, GlossaryDefinition):
            name = glossary.name
            display_name = glossary.display_name or _display_name(name)
            description = glossary.description or f"Auto-provisioned glossary from local CSV import: {name}"
        else:
            name = glossary
            display_name = _display_name(name)
            description = f"Auto-provisioned glossary from local CSV import: {name}"
        payload = {
            "name": name,
            "displayName": display_name,
            "description": description,
            "mutuallyExclusive": False,
        }
        self._client.post("/api/v1/glossaries", json_data=payload)

    def create_glossary_term(self, term: GlossaryTerm) -> None:
        glossary_name = term.glossary_fqn or term.fqn.split(".", 1)[0]
        payload: dict[str, Any] = {
            "name": term.name or term.fqn.rsplit(".", 1)[-1],
            "displayName": term.display_name or _display_name(term.name or term.fqn.rsplit(".", 1)[-1]),
            "description": term.description or f"Auto-provisioned glossary term from local CSV import: {term.fqn}",
            "glossary": glossary_name,
        }
        if term.synonyms:
            payload["synonyms"] = list(term.synonyms)
        if term.owner:
            owner_ref = self._resolve_entity_ref(term.owner)
            if owner_ref:
                payload["owners"] = [owner_ref]
        if term.reviewers:
            reviewer_refs = [
                ref
                for ref in (self._resolve_entity_ref(value) for value in term.reviewers if value)
                if ref
            ]
            if reviewer_refs:
                payload["reviewers"] = reviewer_refs
        if term.parent_fqn and term.parent_fqn != glossary_name:
            payload["parent"] = term.parent_fqn
        self._client.post("/api/v1/glossaryTerms", json_data=payload)

    def _resolve_entity_ref(self, value: str) -> dict[str, str]:
        raw_ref = _entity_ref_from_csv(value)
        if not raw_ref:
            return {}
        ref_type = (raw_ref.get("type") or "user").strip().lower()
        ref_name = (raw_ref.get("name") or "").strip()
        if not ref_name:
            return {}

        # Some OM APIs require id-backed entity references for owners/reviewers.
        if _looks_like_uuid(ref_name):
            return {"type": ref_type, "id": ref_name}

        route = "users" if ref_type == "user" else "teams" if ref_type == "team" else ""
        if route:
            try:
                response = self._client.get(f"/api/v1/{route}/name/{quote(ref_name, safe='')}")
                data = response.data or {}
                entity_id = data.get("id")
                if entity_id:
                    resolved_type = (data.get("type") or ref_type).lower()
                    resolved_name = data.get("name") or ref_name
                    result = {"type": resolved_type, "id": entity_id, "name": resolved_name}
                    fqn = data.get("fullyQualifiedName")
                    if fqn:
                        result["fullyQualifiedName"] = fqn
                    return result
            except Exception:
                return {}

        return {}

    def delete_glossary(self, glossary: dict[str, Any] | str) -> str:
        if isinstance(glossary, dict):
            identifier = glossary.get("id") or glossary.get("fullyQualifiedName") or glossary.get("name") or ""
        else:
            current = self.get_glossary(glossary)
            identifier = (current or {}).get("id") or glossary
        if not identifier:
            return "not_found"
        if _looks_like_uuid(identifier):
            path = f"/api/v1/glossaries/{quote(identifier, safe='')}"
        else:
            path = f"/api/v1/glossaries/name/{quote(identifier, safe='')}"
        try:
            self._client.delete(path, params={"recursive": "true", "hardDelete": "true"})
            return "deleted"
        except NotFoundError:
            return "not_found"


def _display_name(value: str) -> str:
    return value.replace("_", " ").strip() or value


def _looks_like_uuid(value: str) -> bool:
    return len(value) == 36 and value.count("-") == 4


def _entity_ref_from_csv(value: str) -> dict[str, str]:
    raw = (value or "").strip()
    if not raw:
        return {}
    if ":" in raw:
        ref_type, ref_name = raw.split(":", 1)
        ref_type = ref_type.strip() or "user"
        ref_name = ref_name.strip()
    else:
        ref_type = "user"
        ref_name = raw
    payload = {"type": ref_type, "name": ref_name}
    if "." in ref_name:
        payload["fullyQualifiedName"] = ref_name
    return payload
