"""Models for SharePoint DSR classification."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SharePointTarget:
    """A configured SharePoint folder target."""

    site_url: str
    drive_name: str | None = None
    folder_path: str = ""


@dataclass
class SharePointDocument:
    """Normalized SharePoint document metadata."""

    drive_id: str
    item_id: str
    name: str
    web_url: str
    path: str
    site_url: str
    drive_name: str
    e_tag: str = ""
    size: int = 0
    mime_type: str = ""
    created_by: str = ""
    last_modified_by: str = ""
    created_at: str = ""
    modified_at: str = ""
    permissions: list[dict[str, Any]] = field(default_factory=list)

    @property
    def extension(self) -> str:
        if "." not in self.name:
            return ""
        return self.name.rsplit(".", 1)[-1].lower()

    @property
    def owner(self) -> str:
        return self.created_by or self.last_modified_by


@dataclass(frozen=True)
class DetectorFinding:
    """Local deterministic sensitive-data finding."""

    kind: str
    confidence: float
    redacted_evidence: str
    count: int = 1


@dataclass
class ExtractedDocument:
    """Text extracted from a supported document."""

    text: str
    pages_or_sheets: int = 0
    extraction_error: str | None = None


@dataclass
class DSRClassification:
    """Final DSR classification result."""

    classification: str
    confidence: float
    sensitive_types: list[str]
    summary: str
    evidence: list[str] = field(default_factory=list)
    recommended_tags: list[str] = field(default_factory=list)
    recommended_glossary_terms: list[str] = field(default_factory=list)
    owner: str = ""

    def to_extension(self) -> dict[str, Any]:
        return {
            "dsrClassification": self.classification,
            "dsrConfidence": self.confidence,
            "detectedSensitiveTypes": self.sensitive_types,
            "dsrEvidence": self.evidence[:10],
            "documentOwner": self.owner,
        }

