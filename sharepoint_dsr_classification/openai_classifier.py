"""OpenAI DSR classifier."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from .detectors import local_classification
from .models import DSRClassification, DetectorFinding, ExtractedDocument, SharePointDocument
from .settings import SharePointDSRSettings


SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "classification": {
            "type": "string",
            "enum": [
                "NoPersonalData",
                "PersonalData",
                "SensitivePersonalData",
                "FinancialData",
                "HealthData",
                "EmployeeData",
                "CustomerData",
                "Credentials",
                "PCI",
                "HighRisk",
            ],
        },
        "confidence": {"type": "number"},
        "sensitive_types": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "recommended_tags": {"type": "array", "items": {"type": "string"}},
        "recommended_glossary_terms": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "classification",
        "confidence",
        "sensitive_types",
        "summary",
        "evidence",
        "recommended_tags",
        "recommended_glossary_terms",
    ],
}


SYSTEM_PROMPT = """Classify SharePoint documents for Data Subject Request (DSR) discovery.
Use document metadata, local detector findings, and bounded extracted text.
Return only structured JSON.
Prefer conservative classification. Do not quote raw personal data; evidence must be redacted or descriptive.
Recommended tags must use the DSR.<Name> format.
Recommended glossary terms must use the DSR.<Name> format.
"""


class OpenAIDSRClassifier:
    """OpenAI-backed DSR classifier with local-only fallback."""

    def __init__(self, settings: SharePointDSRSettings):
        self._settings = settings
        self._client = httpx.Client(
            base_url=settings.openai_base_url.rstrip("/"),
            timeout=httpx.Timeout(60.0),
            headers={
                "Authorization": f"Bearer {settings.openai_api_key()}",
                "Content-Type": "application/json",
            },
        )

    def close(self) -> None:
        self._client.close()

    def classify(
        self,
        document: SharePointDocument,
        extracted: ExtractedDocument,
        findings: list[DetectorFinding],
    ) -> DSRClassification:
        payload = {
            "model": self._settings.openai_model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(_context(document, extracted, findings, self._settings))},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "dsr_document_classification", "strict": True, "schema": SCHEMA},
            },
            "max_completion_tokens": 1500,
        }
        response_data = self._post_with_retries(payload)
        parsed = json.loads(response_data["choices"][0]["message"]["content"])
        return DSRClassification(
            classification=parsed["classification"],
            confidence=float(parsed["confidence"]),
            sensitive_types=parsed["sensitive_types"],
            summary=parsed["summary"],
            evidence=parsed["evidence"],
            recommended_tags=parsed["recommended_tags"],
            recommended_glossary_terms=parsed["recommended_glossary_terms"],
            owner=document.owner,
        )

    def _post_with_retries(self, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self._client.post("/chat/completions", json=payload)
                if response.status_code == 400 and "max_completion_tokens" in response.text:
                    fallback_payload = dict(payload)
                    fallback_payload["max_tokens"] = fallback_payload.pop("max_completion_tokens")
                    response = self._client.post("/chat/completions", json=fallback_payload)
                response.raise_for_status()
                return response.json()
            except (httpx.HTTPError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(2**attempt)
        raise RuntimeError(f"OpenAI DSR classification failed: {last_error}")


def classify_local(document: SharePointDocument, findings: list[DetectorFinding]) -> DSRClassification:
    classification, sensitive_types, confidence = local_classification(findings)
    evidence = [finding.redacted_evidence for finding in findings[:8]]
    return DSRClassification(
        classification=classification,
        confidence=confidence,
        sensitive_types=sensitive_types,
        summary=f"Local detector classification for {document.name}",
        evidence=evidence,
        recommended_tags=[f"DSR.{classification}"],
        recommended_glossary_terms=[f"DSR.{classification}"],
        owner=document.owner,
    )


def _context(
    document: SharePointDocument,
    extracted: ExtractedDocument,
    findings: list[DetectorFinding],
    settings: SharePointDSRSettings,
) -> dict[str, Any]:
    return {
        "document": {
            "name": document.name,
            "path": document.path,
            "url": document.web_url,
            "owner": document.owner,
            "createdBy": document.created_by,
            "lastModifiedBy": document.last_modified_by,
            "mimeType": document.mime_type,
        },
        "localFindings": [
            {
                "kind": finding.kind,
                "confidence": finding.confidence,
                "count": finding.count,
                "redactedEvidence": finding.redacted_evidence,
            }
            for finding in findings
        ],
        "extractedText": (extracted.text or "")[: settings.max_llm_chars],
        "extractionError": extracted.extraction_error,
    }
