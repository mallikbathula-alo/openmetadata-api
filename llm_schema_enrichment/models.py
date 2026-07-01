"""Data models for LLM-assisted schema enrichment."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LLMGlossaryAction:
    fqn: str
    confidence: float
    reason: str
    description: str = ""


@dataclass(frozen=True)
class LLMTagAction:
    fqn: str
    confidence: float
    reason: str
    description: str = ""


@dataclass
class LLMTableAction:
    description: str = ""
    glossary_terms: list[LLMGlossaryAction] = field(default_factory=list)
    tags: list[LLMTagAction] = field(default_factory=list)


@dataclass
class LLMColumnAction:
    name: str
    description: str = ""
    glossary_terms: list[LLMGlossaryAction] = field(default_factory=list)
    tags: list[LLMTagAction] = field(default_factory=list)


@dataclass
class LLMTableResult:
    table_fqn: str
    table: LLMTableAction = field(default_factory=LLMTableAction)
    columns: list[LLMColumnAction] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
