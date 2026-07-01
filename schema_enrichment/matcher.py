"""Conservative glossary term and tag matching."""

from __future__ import annotations

import re

from .glossary import GlossaryCatalog
from .models import ColumnDoc, GlossaryTerm, MatchCandidate
from .settings import SchemaEnrichmentSettings
from .text import compact, normalize_text, tokens


class GlossaryMatcher:
    """Match parsed column docs to existing glossary terms."""

    def __init__(self, catalog: GlossaryCatalog, settings: SchemaEnrichmentSettings):
        self._catalog = catalog
        self._settings = settings
        self._parent_fqns = catalog.parent_fqns

    def match_column(self, doc: ColumnDoc) -> list[MatchCandidate]:
        candidates: list[MatchCandidate] = []
        for term in self._catalog.terms:
            if self._is_parent_only_term(term):
                continue
            score, reason = self._score(doc, term)
            if score >= self._settings.min_glossary_score:
                candidates.append(MatchCandidate(term=term, score=score, reason=reason))

        candidates.sort(key=lambda item: (item.score, self._prefix_rank(item.term.fqn), -len(item.term.fqn)), reverse=True)
        deduped: list[MatchCandidate] = []
        seen = set()
        for candidate in candidates:
            key = compact(candidate.term.display_name or candidate.term.name)
            if key in seen:
                continue
            deduped.append(candidate)
            seen.add(key)
            if len(deduped) >= self._settings.max_glossary_terms_per_column:
                break
        return deduped

    def _is_parent_only_term(self, term: GlossaryTerm) -> bool:
        if term.fqn not in self._parent_fqns:
            return False
        return term.fqn.count(".") <= 1 or term.fqn.startswith("Governance.")

    def _prefix_rank(self, fqn: str) -> int:
        for index, prefix in enumerate(self._settings.preferred_glossary_prefixes):
            if fqn.startswith(prefix):
                return len(self._settings.preferred_glossary_prefixes) - index
        return 0

    def _score(self, doc: ColumnDoc, term: GlossaryTerm) -> tuple[float, str]:
        name_norm = normalize_text(doc.name)
        name_compact = compact(doc.name)
        # Section headings in DBT docs are broad grouping labels. They are useful
        # for humans, but too noisy for term/tag attachment.
        combined_norm = normalize_text(f"{doc.name} {doc.description}")
        combined_tokens = tokens(combined_norm)
        name_tokens = tokens(doc.name)

        for label in term.labels():
            label_norm = normalize_text(label)
            if not label_norm:
                continue
            label_compact = compact(label)
            if label_compact == name_compact:
                return 0.99, f"exact label match: {label}"
            label_tokens = tokens(label_norm)
            if re.fullmatch(r"[a-z0-9]{2,6}", label_norm) and label_norm in name_tokens:
                return 0.94, f"acronym/name token match: {label}"
            if label_tokens and label_tokens <= name_tokens:
                return 0.90, f"label contained in column name: {label}"
            if label_tokens and label_tokens <= combined_tokens:
                return 0.82, f"label contained in column docs: {label}"

        term_name_tokens = tokens(" ".join(term.labels()))
        if term_name_tokens:
            overlap = len(term_name_tokens & combined_tokens) / len(term_name_tokens)
            if len(term_name_tokens) >= 2 and overlap >= 0.8:
                return 0.78 + min(overlap, 1.0) * 0.08, "high token overlap with term label"
            if len(term_name_tokens) == 1 and next(iter(term_name_tokens)) in tokens(doc.name):
                return 0.84, "single business token in column name"

        return 0.0, ""


class TagMatcher:
    """Infer classification tags from deterministic configured rules."""

    def __init__(self, available_tags: set[str], settings: SchemaEnrichmentSettings):
        self._available_tags = available_tags
        self._settings = settings

    def match_column(self, doc: ColumnDoc, terms: list[MatchCandidate]) -> list[str]:
        term_fqns = [match.term.fqn for match in terms]
        text = normalize_text(
            " ".join(
                [
                    doc.name,
                    doc.description,
                    " ".join(term_fqns),
                    " ".join(match.term.display_name for match in terms),
                ]
            )
        )

        tags: list[str] = []
        for tag_fqn, rule in self._settings.tag_rules.items():
            if tag_fqn not in self._available_tags:
                continue

            matched = False
            for prefix in rule.get("glossary_prefixes", []):
                if any(term_fqn.startswith(prefix) for term_fqn in term_fqns):
                    matched = True
                    break

            if not matched:
                for pattern in rule.get("patterns", []):
                    if re.search(pattern, text, flags=re.IGNORECASE):
                        matched = True
                        break

            if matched:
                tags.append(tag_fqn)
                if len(tags) >= self._settings.max_tags_per_column:
                    break

        return tags
