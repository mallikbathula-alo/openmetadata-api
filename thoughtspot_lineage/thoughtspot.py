"""ThoughtSpot REST API v2 client used by lineage ingestion."""

from __future__ import annotations

from typing import Any, Iterable

import httpx

from .models import TMLDocument, ThoughtSpotObject
from .settings import ThoughtSpotLineageSettings
from .tml import parse_tml_document


class ThoughtSpotAPIError(Exception):
    """Raised when ThoughtSpot returns an API error."""


class ThoughtSpotClient:
    """Small REST API v2 wrapper for metadata search and TML export."""

    def __init__(
        self,
        *,
        host: str,
        api_token: str | None,
        verify_ssl: bool,
        timeout_seconds: float,
        page_size: int,
        user_agent: str,
    ):
        self._host = host.rstrip("/")
        self._base_url = f"{self._host}/api/rest/2.0"
        self._page_size = page_size
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            verify=verify_ssl,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": user_agent,
            },
        )
        if api_token:
            self._set_bearer_token(api_token)

    @classmethod
    def from_settings(cls, settings: ThoughtSpotLineageSettings) -> "ThoughtSpotClient":
        settings.validate()
        client = cls(
            host=settings.ts_host,
            api_token=settings.api_token(),
            verify_ssl=settings.ts_verify_ssl,
            timeout_seconds=settings.ts_request_timeout_seconds,
            page_size=settings.ts_page_size,
            user_agent=settings.user_agent,
        )
        secret_username, secret_key = settings.username_secret_key()
        if secret_username and secret_key:
            client.authenticate(
                username=secret_username,
                secret_key=secret_key,
                validity_time_in_sec=settings.ts_token_validity_seconds,
                org_id=settings.ts_org_id,
            )
        else:
            username, password = settings.username_password()
            if username and password:
                client.authenticate(
                    username=username,
                    password=password,
                    validity_time_in_sec=settings.ts_token_validity_seconds,
                    org_id=settings.ts_org_id,
                )
        return client

    @property
    def host(self) -> str:
        return self._host

    def close(self) -> None:
        self._client.close()

    def authenticate(
        self,
        *,
        username: str,
        validity_time_in_sec: int,
        password: str | None = None,
        secret_key: str | None = None,
        org_id: int | None = None,
    ) -> str:
        """Mint a full-access REST API v2 bearer token for this client session."""

        payload: dict[str, Any] = {
            "username": username,
            "validity_time_in_sec": validity_time_in_sec,
        }
        if password:
            payload["password"] = password
        if secret_key:
            payload["secret_key"] = secret_key
        if org_id is not None:
            payload["org_id"] = org_id

        data = self._post("auth/token/full", payload, auth_required=False)
        token = _extract_token(data)
        if not token:
            raise ThoughtSpotAPIError("auth/token/full response did not contain a bearer token")
        self._set_bearer_token(token)
        return token

    def search_metadata(
        self,
        object_type: str,
        identifiers: Iterable[str] | None = None,
        *,
        include_details: bool = False,
        limit: int | None = None,
        tag_identifiers: Iterable[str] | None = None,
    ) -> list[ThoughtSpotObject]:
        """Search ThoughtSpot metadata by type and optional identifiers."""

        requested_ids = [item for item in identifiers or [] if item]
        requested_tags = [item for item in tag_identifiers or [] if item]
        if requested_ids:
            payload = {
                "metadata": [{"type": object_type, "identifier": item} for item in requested_ids],
                "include_details": include_details,
            }
            if requested_tags:
                payload["tag_identifiers"] = requested_tags
            return [_metadata_object(item, object_type, self._host) for item in self._post("metadata/search", payload)]

        objects: list[ThoughtSpotObject] = []
        offset = 0
        while True:
            payload = {
                "metadata": [{"type": object_type}],
                "record_offset": offset,
                "record_size": min(self._page_size, limit - len(objects)) if limit is not None else self._page_size,
                "include_details": include_details,
            }
            if requested_tags:
                payload["tag_identifiers"] = requested_tags
            page = self._post("metadata/search", payload)
            items = [_metadata_object(item, object_type, self._host) for item in page]
            objects.extend(items)
            if limit is not None and len(objects) >= limit:
                return objects[:limit]
            if len(items) < self._page_size:
                break
            offset += self._page_size
        return objects

    def resolve_tag_identifiers(self, tag_names: Iterable[str]) -> list[str]:
        """Resolve ThoughtSpot tag display names to identifiers for metadata/search."""

        requested = [item.strip() for item in tag_names if item and item.strip()]
        if not requested:
            return []

        tag_objects = self.search_metadata("TAG", include_details=True)
        resolved: list[str] = []
        for tag_name in requested:
            match = _find_tag_object(tag_objects, tag_name)
            resolved.append(match.identifier if match and match.identifier else tag_name)
        return resolved

    def export_tml(self, object_ids: Iterable[str], *, export_associated: bool = False) -> list[TMLDocument]:
        """Export TML for one or more ThoughtSpot objects."""

        ids = [item for item in object_ids if item]
        if not ids:
            return []

        return self.export_tml_metadata(
            [{"identifier": item} for item in ids],
            export_associated=export_associated,
        )

    def export_tml_metadata(
        self,
        metadata: Iterable[dict[str, str]],
        *,
        export_associated: bool = False,
    ) -> list[TMLDocument]:
        """Export TML for ThoughtSpot metadata descriptors."""

        metadata_items = [item for item in metadata if item.get("identifier")]
        if not metadata_items:
            return []

        payload = {
            "metadata": metadata_items,
            "export_associated": export_associated,
            "export_fqn": True,
            "edoc_format": "JSON",
        }
        rows = self._post("metadata/tml/export", payload)
        return [_tml_document(row) for row in rows if _row_edoc(row)]

    def _post(self, endpoint: str, payload: dict[str, Any], *, auth_required: bool = True) -> list[dict[str, Any]]:
        if auth_required and "Authorization" not in self._client.headers:
            raise ThoughtSpotAPIError("ThoughtSpot bearer token is not configured")
        url = f"{self._base_url}/{endpoint.lstrip('/')}"
        response = self._client.post(url, json=payload)
        if response.status_code >= 400:
            raise ThoughtSpotAPIError(f"{endpoint} failed with {response.status_code}: {response.text}")
        try:
            data = response.json()
        except ValueError as exc:
            raise ThoughtSpotAPIError(f"{endpoint} did not return JSON: {response.text[:300]}") from exc
        return _items(data)

    def _set_bearer_token(self, token: str) -> None:
        normalized = token.strip()
        if normalized.lower().startswith("bearer "):
            normalized = normalized.split(None, 1)[1]
        self._client.headers["Authorization"] = f"Bearer {normalized}"


def _items(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    for key in ("data", "metadata", "object", "objects", "items", "records", "details"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return [data]


def _extract_token(rows: list[dict[str, Any]]) -> str | None:
    for row in rows:
        token = _extract_token_from_value(row)
        if token:
            return token
    return None


def _extract_token_from_value(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in ("token", "access_token", "bearer_token", "authToken"):
            token = value.get(key)
            if isinstance(token, str) and token.strip():
                return token.strip()
        for child in value.values():
            token = _extract_token_from_value(child)
            if token:
                return token
    elif isinstance(value, list):
        for child in value:
            token = _extract_token_from_value(child)
            if token:
                return token
    return None


def _metadata_object(row: dict[str, Any], fallback_type: str, host: str) -> ThoughtSpotObject:
    identifier = str(
        row.get("id")
        or row.get("metadata_id")
        or row.get("metadataId")
        or row.get("identifier")
        or row.get("guid")
        or ""
    )
    name = str(row.get("name") or row.get("metadata_name") or row.get("display_name") or identifier)
    object_type = str(row.get("type") or row.get("metadata_type") or row.get("object_type") or fallback_type)
    description = row.get("description") or row.get("metadata_description")
    source_url = row.get("source_url") or row.get("url")
    if not source_url and object_type.upper() == "LIVEBOARD" and identifier:
        source_url = f"{host}/#/pinboard/{identifier}"
    return ThoughtSpotObject(
        identifier=identifier,
        name=name,
        object_type=object_type,
        description=description,
        source_url=source_url,
        raw=row,
    )


def _row_edoc(row: dict[str, Any]) -> str | dict[str, Any] | None:
    return row.get("edoc") or row.get("tml") or row.get("content")


def _tml_document(row: dict[str, Any]) -> TMLDocument:
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    identifier = str(
        info.get("id")
        or info.get("identifier")
        or row.get("id")
        or row.get("metadata_id")
        or row.get("identifier")
        or ""
    )
    name = str(info.get("name") or row.get("name") or row.get("metadata_name") or identifier)
    object_type = str(info.get("type") or row.get("type") or row.get("metadata_type") or "")
    return TMLDocument(
        identifier=identifier,
        name=name,
        object_type=object_type,
        document=parse_tml_document(_row_edoc(row)),
        raw=row,
    )


def _find_tag_object(tag_objects: list[ThoughtSpotObject], tag_name: str) -> ThoughtSpotObject | None:
    wanted = _normalize_name(tag_name)
    for tag_object in tag_objects:
        names = [tag_object.name]
        raw = tag_object.raw
        for key in ("display_name", "displayName", "tag_name", "tagName", "fullyQualifiedName"):
            value = raw.get(key)
            if isinstance(value, str):
                names.append(value)
        if any(_normalize_name(name) == wanted for name in names if name):
            return tag_object
    return None


def _normalize_name(value: str) -> str:
    return "".join(char for char in value.lower() if char.isalnum())
