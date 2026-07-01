"""Publish SharePoint document DSR classifications to OpenMetadata."""

from __future__ import annotations

import re
import threading
from typing import Any

from src.asset_provisioner import AssetProvisioner
from src.http_client import NotFoundError, OMAPIError, ProxyAwareClient

from .models import DSRClassification, SharePointDocument
from .settings import SharePointDSRSettings


class OpenMetadataDocumentPublisher:
    """Create/update SharePoint documents as OpenMetadata containers."""

    def __init__(self, client: ProxyAwareClient, settings: SharePointDSRSettings):
        self._client = client
        self._settings = settings
        self._provisioner = AssetProvisioner(client)
        self._provisioning_lock = threading.Lock()

    def publish(self, document: SharePointDocument, classification: DSRClassification) -> str:
        with self._provisioning_lock:
            service_name = self._ensure_storage_service()
            tag_labels = self._ensure_tags(classification)
            glossary_labels = self._ensure_glossary_terms(classification)
        payload = self._container_payload(document, classification, service_name, tag_labels + glossary_labels)
        existing = self._get_container(payload["fullyQualifiedName"])
        if existing:
            self._patch_container(existing, document, classification, tag_labels + glossary_labels)
            return "updated"
        self._client.post("/api/v1/containers", json_data=payload)
        return "created"

    def _ensure_storage_service(self) -> str:
        name = self._settings.om_storage_service_name
        try:
            self._client.get(f"/api/v1/services/storageServices/name/{name}")
            return name
        except NotFoundError:
            pass

        payload = {
            "name": name,
            "displayName": self._settings.om_storage_service_display_name,
            "serviceType": "CustomStorage",
            "description": "SharePoint documents cataloged for DSR classification.",
            "connection": {"config": {"type": "CustomStorage"}},
        }
        self._client.post("/api/v1/services/storageServices", json_data=payload)
        return name

    def _ensure_tags(self, classification: DSRClassification) -> list[dict[str, str]]:
        tags = set(classification.recommended_tags)
        tags.add(f"DSR.{classification.classification}")
        labels = []
        for tag_fqn in sorted(tags):
            result = self._provisioner.ensure_tag_exists(
                tag_fqn,
                tag_description=f"DSR classification tag: {tag_fqn}",
                default_classification=self._settings.default_dsr_classification,
            )
            if result.success:
                labels.append({"tagFQN": result.fqn, "labelType": "Automated", "state": "Confirmed", "source": "Classification"})
        return labels

    def _ensure_glossary_terms(self, classification: DSRClassification) -> list[dict[str, str]]:
        terms = set(classification.recommended_glossary_terms)
        terms.add(f"DSR.{classification.classification}")
        labels = []
        for term_fqn in sorted(terms):
            result = self._provisioner.ensure_glossary_term_exists(
                term_fqn,
                term_description=f"DSR glossary term: {term_fqn}",
                default_glossary=self._settings.default_dsr_glossary,
            )
            if result.success:
                labels.append({"tagFQN": result.fqn, "labelType": "Automated", "state": "Confirmed", "source": "Glossary"})
        return labels

    def _container_payload(
        self,
        document: SharePointDocument,
        classification: DSRClassification,
        service_name: str,
        labels: list[dict[str, str]],
    ) -> dict[str, Any]:
        name = document_container_name(document)
        return {
            "name": name,
            "displayName": document.name,
            "fullyQualifiedName": f"{service_name}.{name}",
            "service": service_name,
            "description": _description(document, classification),
            "prefix": document.path,
            "numberOfObjects": 1,
            "size": document.size,
            "fileFormats": [document.extension.upper()] if document.extension else [],
            "tags": labels,
            "extension": _extension(document, classification),
        }

    def _get_container(self, fqn: str) -> dict[str, Any] | None:
        from urllib.parse import quote

        try:
            response = self._client.get(f"/api/v1/containers/name/{quote(fqn, safe='')}", params={"fields": "tags,owner,extension"})
            return response.data
        except NotFoundError:
            return None

    def _patch_container(
        self,
        existing: dict[str, Any],
        document: SharePointDocument,
        classification: DSRClassification,
        labels: list[dict[str, str]],
    ) -> None:
        from urllib.parse import quote

        existing_fqns = {(label.get("tagFQN") or "").lower() for label in existing.get("tags") or []}
        operations = [
            {"op": "add", "path": "/description", "value": _description(document, classification)},
            {"op": "add", "path": "/extension", "value": _extension(document, classification)},
        ]
        for label in labels:
            if label["tagFQN"].lower() not in existing_fqns:
                operations.append({"op": "add", "path": "/tags/-", "value": label})
        self._client.patch(f"/api/v1/containers/name/{quote(existing['fullyQualifiedName'], safe='')}", json_data=operations)


def document_container_name(document: SharePointDocument) -> str:
    base = re.sub(r"[^A-Za-z0-9_]+", "_", document.path).strip("_")
    if not base:
        base = re.sub(r"[^A-Za-z0-9_]+", "_", document.name).strip("_")
    suffix = re.sub(r"[^A-Za-z0-9]+", "", document.item_id)[-10:]
    return f"{base}_{suffix}" if suffix and not base.endswith(suffix) else base


def _description(document: SharePointDocument, classification: DSRClassification) -> str:
    return (
        f"SharePoint document cataloged for DSR discovery.\n\n"
        f"- SharePoint URL: {document.web_url}\n"
        f"- Owner: {document.owner or 'Unknown'}\n"
        f"- DSR classification: {classification.classification}\n"
        f"- Confidence: {classification.confidence:.2f}\n\n"
        f"{classification.summary}"
    )


def _extension(document: SharePointDocument, classification: DSRClassification) -> dict[str, Any]:
    value = classification.to_extension()
    value.update(
        {
            "sharepointUrl": document.web_url,
            "sharepointSite": document.site_url,
            "documentLibrary": document.drive_name,
            "driveItemId": document.item_id,
            "driveId": document.drive_id,
            "sourceETag": document.e_tag,
            "sourcePath": document.path,
            "lastModifiedAt": document.modified_at,
        }
    )
    return value
