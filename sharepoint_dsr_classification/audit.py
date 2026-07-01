"""Audit and progress logging for SharePoint DSR classification."""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import DSRClassification, SharePointDocument


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def document_fingerprint(document: SharePointDocument) -> str:
    return _hash({"drive_id": document.drive_id, "item_id": document.item_id, "e_tag": document.e_tag, "size": document.size})


@dataclass(frozen=True)
class DocumentAuditRecord:
    timestamp: str
    document_id: str
    document_path: str
    fingerprint: str
    settings_hash: str
    status: str
    dry_run: bool
    classification: str = ""
    confidence: float = 0.0
    error: str | None = None


class DocumentAuditStore:
    """Thread-safe JSONL audit store keyed by document ID, eTag, and settings."""

    def __init__(self, path: str | Path):
        self._path = Path(path).expanduser()
        self._lock = threading.Lock()
        self._completed: set[tuple[str, str, str]] = set()
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        with self._path.open() as handle:
            for line in handle:
                try:
                    record = DocumentAuditRecord(**json.loads(line))
                except (TypeError, json.JSONDecodeError):
                    continue
                if record.status == "success" and not record.dry_run:
                    self._completed.add((record.document_id, record.fingerprint, record.settings_hash))

    def is_completed(self, document_id: str, fingerprint: str, settings_hash: str) -> bool:
        return (document_id, fingerprint, settings_hash) in self._completed

    def record(
        self,
        document: SharePointDocument,
        fingerprint: str,
        settings_hash: str,
        status: str,
        dry_run: bool,
        classification: DSRClassification | None = None,
        error: str | None = None,
    ) -> None:
        record = DocumentAuditRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            document_id=document.item_id,
            document_path=document.path,
            fingerprint=fingerprint,
            settings_hash=settings_hash,
            status=status,
            dry_run=dry_run,
            classification=classification.classification if classification else "",
            confidence=classification.confidence if classification else 0.0,
            error=error,
        )
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as handle:
                handle.write(json.dumps(asdict(record), sort_keys=True) + "\n")
            if status == "success" and not dry_run:
                self._completed.add((document.item_id, fingerprint, settings_hash))


class DocumentProgressLog:
    """Human-readable per-document progress log."""

    def __init__(self, path: str | Path):
        self._path = Path(path).expanduser()
        self._lock = threading.Lock()

    def record(
        self,
        *,
        document: SharePointDocument,
        classification: DSRClassification | None,
        om_status: str,
        errors: int,
    ) -> None:
        block = (
            f"Document: {document.path}\n"
            f"    - Owner: {document.owner or 'Unknown'}\n"
            f"    - Type: {document.extension.upper() or 'Unknown'}\n"
            f"    - DSR classification: {classification.classification if classification else 'Unclassified'}\n"
            f"    - Confidence: {classification.confidence if classification else 0.0:.2f}\n"
            f"    - OM entry: {om_status}\n"
            f"    - Errors: {errors}\n\n"
        )
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as handle:
                handle.write(block)


class ResultsWriter:
    """Thread-safe JSONL classification result writer."""

    def __init__(self, path: str | Path):
        self._path = Path(path).expanduser()
        self._lock = threading.Lock()

    def record(self, document: SharePointDocument, classification: DSRClassification, om_status: str) -> None:
        payload = {
            "document": {
                "id": document.item_id,
                "name": document.name,
                "path": document.path,
                "webUrl": document.web_url,
                "owner": document.owner,
                "eTag": document.e_tag,
                "size": document.size,
                "modifiedAt": document.modified_at,
            },
            "classification": {
                "category": classification.classification,
                "confidence": classification.confidence,
                "sensitiveTypes": classification.sensitive_types,
                "summary": classification.summary,
                "evidence": classification.evidence,
                "tags": classification.recommended_tags,
                "glossaryTerms": classification.recommended_glossary_terms,
            },
            "openMetadataStatus": om_status,
        }
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as handle:
                handle.write(json.dumps(payload, sort_keys=True) + "\n")

