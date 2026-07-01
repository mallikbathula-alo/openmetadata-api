"""Deterministic sensitive-data detectors."""

from __future__ import annotations

import re
from collections import Counter

from .models import DetectorFinding


PATTERNS: list[tuple[str, re.Pattern[str], float]] = [
    ("Email", re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I), 0.95),
    ("USPhone", re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}\b"), 0.80),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), 0.98),
    ("CreditCard", re.compile(r"\b(?:\d[ -]*?){13,19}\b"), 0.72),
    ("BankRouting", re.compile(r"\brouting(?:\s+number)?[:\s]+\d{9}\b", re.I), 0.90),
    ("Credential", re.compile(r"\b(api[_-]?key|secret|password|token)\b\s*[:=]\s*\S+", re.I), 0.95),
    ("Health", re.compile(r"\b(diagnosis|medical record|patient|prescription|treatment|health condition)\b", re.I), 0.80),
]


def detect_sensitive_data(text: str, max_evidence: int = 12) -> list[DetectorFinding]:
    findings = []
    for kind, pattern, confidence in PATTERNS:
        matches = list(pattern.finditer(text or ""))
        if not matches:
            continue
        snippets = [_redact_snippet(text, match.start(), match.end()) for match in matches[:max_evidence]]
        findings.append(
            DetectorFinding(
                kind=kind,
                confidence=confidence,
                redacted_evidence=" | ".join(snippets),
                count=len(matches),
            )
        )
    return findings


def local_classification(findings: list[DetectorFinding]) -> tuple[str, list[str], float]:
    if not findings:
        return "NoPersonalData", [], 0.70
    kinds = [finding.kind for finding in findings]
    counter = Counter(kinds)
    sensitive = {"SSN", "CreditCard", "BankRouting", "Credential", "Health"}
    if any(kind in sensitive for kind in kinds):
        return "SensitivePersonalData", sorted(counter), max(f.confidence for f in findings)
    return "PersonalData", sorted(counter), max(f.confidence for f in findings)


def _redact_snippet(text: str, start: int, end: int, window: int = 70) -> str:
    prefix = text[max(0, start - window) : start]
    suffix = text[end : min(len(text), end + window)]
    return " ".join((prefix + "[REDACTED]" + suffix).split())

