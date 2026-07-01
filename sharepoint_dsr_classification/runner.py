"""Concurrent SharePoint DSR classification runner."""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from fnmatch import fnmatchcase

from schema_enrichment.openmetadata import OpenMetadataAccess

from .audit import DocumentAuditStore, DocumentProgressLog, ResultsWriter, document_fingerprint
from .detectors import detect_sensitive_data
from .extractor import extract_document_text
from .graph import GraphClient
from .models import DSRClassification, SharePointDocument
from .om_publisher import OpenMetadataDocumentPublisher
from .openai_classifier import OpenAIDSRClassifier, classify_local
from .settings import SharePointDSRSettings


class SharePointDSRRunner:
    """Coordinates SharePoint crawl, classification, OM publishing, and audit."""

    def __init__(
        self,
        settings: SharePointDSRSettings,
        graph_client: GraphClient | None = None,
        om_access: OpenMetadataAccess | None = None,
        classifier: OpenAIDSRClassifier | None = None,
    ):
        self._settings = settings
        self._graph = graph_client or GraphClient(settings)
        self._om = om_access
        if settings.publish_to_om and not settings.dry_run and self._om is None:
            self._om = OpenMetadataAccess.from_env()
        self._classifier = classifier if classifier is not None else (None if settings.local_only else OpenAIDSRClassifier(settings))

    def close(self) -> None:
        self._graph.close()
        if self._om:
            self._om.close()
        if self._classifier:
            self._classifier.close()

    def run(self) -> dict:
        documents = self._collect_documents()
        audit = DocumentAuditStore(self._settings.audit_file)
        progress = DocumentProgressLog(self._settings.document_progress_log_file)
        results = ResultsWriter(self._settings.results_file)
        settings_hash = self._settings_hash()
        publisher = None
        if self._settings.publish_to_om and not self._settings.dry_run:
            if self._om is None:
                self._om = OpenMetadataAccess.from_env()
            publisher = OpenMetadataDocumentPublisher(self._om.client, self._settings)
        summary = {
            "dry_run": self._settings.dry_run,
            "documents_seen": len(documents),
            "documents_classified": 0,
            "documents_published": 0,
            "documents_skipped_audit": 0,
            "errors": 0,
            "details": [],
        }

        def process(document: SharePointDocument) -> dict:
            fingerprint = document_fingerprint(document)
            if self._settings.skip_completed and audit.is_completed(document.item_id, fingerprint, settings_hash):
                return {"status": "audit_skipped", "document": document, "om_status": "skipped"}

            try:
                content = self._graph.download(document)
                extracted = extract_document_text(document, content, self._settings)
                findings = detect_sensitive_data(extracted.text, self._settings.max_evidence_snippets)
                classification = (
                    classify_local(document, findings)
                    if self._settings.local_only or self._classifier is None
                    else self._classifier.classify(document, extracted, findings)
                )
                om_status = "dry-run"
                if publisher is not None:
                    om_status = publisher.publish(document, classification)
                    audit.record(document, fingerprint, settings_hash, "success", False, classification)
                elif not self._settings.dry_run:
                    audit.record(document, fingerprint, settings_hash, "success", False, classification)
                results.record(document, classification, om_status)
                return {"status": "classified", "document": document, "classification": classification, "om_status": om_status}
            except Exception as exc:
                if not self._settings.dry_run:
                    audit.record(document, fingerprint, settings_hash, "error", False, error=str(exc))
                return {"status": "error", "document": document, "error": str(exc), "om_status": "error"}

        with ThreadPoolExecutor(max_workers=max(1, self._settings.concurrency)) as executor:
            futures = [executor.submit(process, document) for document in documents]
            for future in as_completed(futures):
                result = future.result()
                document = result["document"]
                classification = result.get("classification")
                errors = 1 if result["status"] == "error" else 0
                progress.record(
                    document=document,
                    classification=classification,
                    om_status=result.get("om_status", ""),
                    errors=errors,
                )
                if result["status"] == "audit_skipped":
                    summary["documents_skipped_audit"] += 1
                elif result["status"] == "error":
                    summary["errors"] += 1
                else:
                    summary["documents_classified"] += 1
                    if result.get("om_status") in {"created", "updated"}:
                        summary["documents_published"] += 1
                summary["details"].append(_detail(result))

        return summary

    def _collect_documents(self) -> list[SharePointDocument]:
        documents: list[SharePointDocument] = []
        for target in self._settings.targets:
            for document in self._graph.iter_documents(target):
                if not _document_matches_globs(document, self._settings.document_globs):
                    continue
                documents.append(document)
                if self._settings.max_documents is not None and len(documents) >= self._settings.max_documents:
                    return documents
        return documents

    def _settings_hash(self) -> str:
        payload = {
            "model": self._settings.openai_model,
            "local_only": self._settings.local_only,
            "publish_to_om": self._settings.publish_to_om,
            "min_confidence": self._settings.min_confidence,
            "max_llm_chars": self._settings.max_llm_chars,
            "default_dsr_glossary": self._settings.default_dsr_glossary,
            "default_dsr_classification": self._settings.default_dsr_classification,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _document_matches_globs(document: SharePointDocument, patterns: list[str]) -> bool:
    if not patterns:
        return True
    candidates = [document.path, document.name, document.web_url]
    return any(fnmatchcase(candidate, pattern) for pattern in patterns for candidate in candidates if candidate)


def _detail(result: dict) -> dict:
    document = result["document"]
    classification = result.get("classification")
    return {
        "document": document.path,
        "status": result["status"],
        "classification": classification.classification if classification else "",
        "confidence": classification.confidence if classification else 0.0,
        "om_status": result.get("om_status", ""),
        "error": result.get("error", ""),
    }


def print_summary(summary: dict, output_json: bool = False) -> None:
    if output_json:
        print(json.dumps(summary, indent=2))
        return
    print("SharePoint DSR classification complete")
    print(f"  Dry run: {summary['dry_run']}")
    print(f"  Documents seen: {summary['documents_seen']}")
    print(f"  Documents classified: {summary['documents_classified']}")
    print(f"  Documents published: {summary['documents_published']}")
    print(f"  Documents skipped by audit: {summary['documents_skipped_audit']}")
    print(f"  Errors: {summary['errors']}")
