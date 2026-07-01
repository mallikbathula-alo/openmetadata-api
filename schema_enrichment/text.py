"""Text normalization helpers for deterministic matching."""

from __future__ import annotations

import re


STOPWORDS = {
    "a",
    "an",
    "and",
    "as",
    "by",
    "for",
    "from",
    "in",
    "is",
    "of",
    "on",
    "or",
    "the",
    "to",
    "total",
    "value",
}


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", value)
    text = text.lower().replace("_", " ").replace("-", " ")
    text = re.sub(r"[^a-z0-9%]+", " ", text)
    text = text.replace("%", " percent")
    return re.sub(r"\s+", " ", text).strip()


def tokens(value: str | None) -> set[str]:
    return {token for token in normalize_text(value).split() if token and token not in STOPWORDS}


def compact(value: str | None) -> str:
    return normalize_text(value).replace(" ", "")

