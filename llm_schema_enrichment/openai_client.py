"""OpenAI Chat Completions client for structured LLM enrichment."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from .models import LLMColumnAction, LLMGlossaryAction, LLMTableAction, LLMTableResult, LLMTagAction
from .settings import LLMSchemaEnrichmentSettings


OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "table": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "description": {"type": "string"},
                "glossary_terms": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "fqn": {"type": "string"},
                            "confidence": {"type": "number"},
                            "reason": {"type": "string"},
                            "description": {"type": "string"},
                        },
                        "required": ["fqn", "confidence", "reason", "description"],
                    },
                },
                "tags": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "fqn": {"type": "string"},
                            "confidence": {"type": "number"},
                            "reason": {"type": "string"},
                            "description": {"type": "string"},
                        },
                        "required": ["fqn", "confidence", "reason", "description"],
                    },
                },
            },
            "required": ["description", "glossary_terms", "tags"],
        },
        "columns": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "glossary_terms": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "fqn": {"type": "string"},
                                "confidence": {"type": "number"},
                                "reason": {"type": "string"},
                                "description": {"type": "string"},
                            },
                            "required": ["fqn", "confidence", "reason", "description"],
                        },
                    },
                    "tags": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "fqn": {"type": "string"},
                                "confidence": {"type": "number"},
                                "reason": {"type": "string"},
                                "description": {"type": "string"},
                            },
                            "required": ["fqn", "confidence", "reason", "description"],
                        },
                    },
                },
                "required": ["name", "description", "glossary_terms", "tags"],
            },
        }
    },
    "required": ["table", "columns"],
}


SYSTEM_PROMPT = """You enrich OpenMetadata table schemas from DBT documentation and SQL context.
Use the provided table FQN, DBT docs, SQL/query context, column names, types, current descriptions, existing labels, sensitivity hints, existing glossary candidates, existing tag candidates, and bootstrap tag candidates.

Rules:
- Populate concise business-friendly table and column descriptions when DBT docs or SQL context provides enough evidence.
- Prefer DBT column descriptions over inference. Use SQL only to clarify source, transformation, or business meaning.
- Prefer existing glossary/tag FQNs when they fit.
- Use bootstrap tag candidate FQNs for personal data, credentials, and retail payment data only when they are provided in the context.
- Tags are OpenMetadata classification tags. Recommend tags as Classification.Tag FQNs.
- If creation_policy.create_missing_glossary_terms is false, recommend only FQNs listed in existing_glossary_candidates.
- If creation_policy.create_missing_tags is false, recommend only FQNs listed in existing_tag_candidates or bootstrap_tag_candidates.
- Do not invent taxonomy values, classifications, glossaries, or glossary terms when creation is disabled.
- Recommend a new glossary term or tag only when creation_policy allows it, no existing candidate fits, and confidence is high.
- New glossary terms must use the default glossary prefix from creation_policy, unless the context clearly points to another existing glossary.
- New tags must use the default classification prefix from creation_policy, unless an existing classification candidate is clearly better.
- Direct personal, contact, identity, financial, credential, or regulated data must receive a column-level classification tag. For example, an email address column should be tagged as RetailPersonalData.Email when no better existing tag candidate is available.
- Do not use OpenMetadata's built-in PII or PersonalData classifications for detailed subtype tags when they are used for mutually-exclusive sensitivity labels.
- Treat encrypted, hashed, or tokenized direct identifiers as sensitive because they still represent regulated personal data.
- Do not add PII/security tags to metrics, counts, statuses, flags, preferences, or domains unless the value itself is a direct identifier.
- Return table-level labels for the table as a whole and column-level labels only for columns where the label directly applies.
- When column_chunk is present, return updates only for columns included in that chunk.
- In the columns array, include only columns that need a description, glossary term, or tag update. Omit unchanged columns.
- Keep generated table and column descriptions under 180 characters.
- Keep tag/glossary descriptions under 160 characters and reasons under 90 characters.
- Leave description empty when there is not enough evidence to improve it.
- Keep reasons short.
"""


COMPACT_RETRY_PROMPT = """The previous response was not parseable JSON, usually because it was too long.
Return only valid JSON matching the schema. Keep the response compact:
- Include only columns that need updates.
- Prefer tags and descriptions over lengthy reasons.
- Use empty arrays instead of explanatory text when uncertain.
"""


class OpenAILLMClient:
    """Minimal OpenAI API client using httpx to avoid a new SDK dependency."""

    def __init__(self, settings: LLMSchemaEnrichmentSettings):
        self._settings = settings
        self._client = httpx.Client(
            base_url=settings.openai_base_url.rstrip("/"),
            timeout=httpx.Timeout(settings.request_timeout_seconds),
            headers={
                "Authorization": f"Bearer {settings.api_key()}",
                "Content-Type": "application/json",
            },
        )

    def close(self) -> None:
        self._client.close()

    def enrich_table(self, context: dict[str, Any]) -> LLMTableResult:
        payload = self._build_payload(context, self._settings.max_output_tokens)
        response_data = self._post_with_retries("/chat/completions", payload)
        try:
            parsed = self._parse_response_data(response_data, context["table"]["fqn"])
        except RuntimeError as first_error:
            retry_tokens = max(self._settings.retry_max_output_tokens, self._settings.max_output_tokens)
            if retry_tokens <= self._settings.max_output_tokens:
                raise
            retry_payload = self._build_payload(
                context,
                retry_tokens,
                extra_system_prompt=COMPACT_RETRY_PROMPT,
            )
            retry_response_data = self._post_with_retries("/chat/completions", retry_payload)
            try:
                parsed = self._parse_response_data(retry_response_data, context["table"]["fqn"])
            except RuntimeError as retry_error:
                raise RuntimeError(f"{retry_error}; first attempt error: {first_error}") from retry_error
        return _parse_table_result(context["table"]["fqn"], parsed)

    def _build_payload(
        self,
        context: dict[str, Any],
        max_tokens: int,
        *,
        extra_system_prompt: str = "",
    ) -> dict[str, Any]:
        system_prompt = SYSTEM_PROMPT if not extra_system_prompt else f"{SYSTEM_PROMPT}\n{extra_system_prompt}"
        return {
            "model": self._settings.openai_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(context, separators=(",", ":"), sort_keys=True)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "openmetadata_schema_enrichment",
                    "strict": True,
                    "schema": OUTPUT_SCHEMA,
                },
            },
            "max_completion_tokens": max_tokens,
        }

    def _parse_response_data(self, response_data: dict[str, Any], table_fqn: str) -> dict[str, Any]:
        choice = (response_data.get("choices") or [{}])[0]
        finish_reason = choice.get("finish_reason") or ""
        message = choice.get("message") or {}
        content = message.get("content") or ""
        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            tail = content[-240:].replace("\n", " ")
            raise RuntimeError(
                "OpenAI returned invalid JSON "
                f"for {table_fqn}; finish_reason={finish_reason or 'unknown'}; "
                f"response_chars={len(content)}; json_error={exc}; response_tail={tail!r}"
            ) from exc

    def _post_with_retries(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self._client.post(path, json=payload)
                if response.status_code == 400 and "max_completion_tokens" in response.text:
                    fallback_payload = dict(payload)
                    fallback_payload["max_tokens"] = fallback_payload.pop("max_completion_tokens")
                    response = self._client.post(path, json=fallback_payload)
                response.raise_for_status()
                return response.json()
            except (httpx.HTTPError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(2**attempt)
        raise RuntimeError(f"OpenAI request failed: {last_error}")


def _parse_table_result(table_fqn: str, parsed: dict[str, Any]) -> LLMTableResult:
    table_action_raw = parsed.get("table") or {}
    table_action = LLMTableAction(
        description=table_action_raw.get("description", ""),
        glossary_terms=_parse_glossary_actions(table_action_raw.get("glossary_terms", [])),
        tags=_parse_tag_actions(table_action_raw.get("tags", [])),
    )
    columns: list[LLMColumnAction] = []
    for column in parsed.get("columns", []):
        columns.append(
            LLMColumnAction(
                name=column.get("name", ""),
                description=column.get("description", ""),
                glossary_terms=_parse_glossary_actions(column.get("glossary_terms", [])),
                tags=_parse_tag_actions(column.get("tags", [])),
            )
        )
    return LLMTableResult(table_fqn=table_fqn, table=table_action, columns=columns, raw=parsed)


def _parse_glossary_actions(items: list[dict[str, Any]]) -> list[LLMGlossaryAction]:
    return [
        LLMGlossaryAction(
            fqn=item.get("fqn", ""),
            confidence=float(item.get("confidence", 0)),
            reason=item.get("reason", ""),
            description=item.get("description", ""),
        )
        for item in items
        if item.get("fqn")
    ]


def _parse_tag_actions(items: list[dict[str, Any]]) -> list[LLMTagAction]:
    return [
        LLMTagAction(
            fqn=item.get("fqn", ""),
            confidence=float(item.get("confidence", 0)),
            reason=item.get("reason", ""),
            description=item.get("description", ""),
        )
        for item in items
        if item.get("fqn")
    ]
