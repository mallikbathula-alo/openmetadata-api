"""Configuration for LLM-assisted schema enrichment."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


DEFAULT_CONFIG_PATH = Path("config/llm_schema_enrichment.json")


def _parse_bool(value: str | bool | None, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class LLMSchemaEnrichmentSettings:
    """Settings loaded from JSON plus env overrides."""

    openai_api_key_env: str = "OPENAI_API_KEY"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-5.1"
    request_timeout_seconds: float = 180.0
    max_output_tokens: int = 12000
    retry_max_output_tokens: int = 20000
    max_table_description_chars: int = 1200
    max_column_description_chars: int = 220
    max_dbt_docs_chars: int = 5000
    max_sql_context_chars: int = 5000
    max_candidate_glossary_terms: int = 45
    max_candidate_tags: int = 45
    bootstrap_tag_catalog_file: str = "config/retail_personal_data_tags.json"
    max_bootstrap_tag_candidates: int = 35
    max_columns_per_llm_call: int = 100
    max_glossary_terms_per_column: int = 3
    max_tags_per_column: int = 4
    min_confidence: float = 0.72
    create_missing_glossary_terms: bool = True
    create_missing_tags: bool = True
    mutually_exclusive_tag_classifications: list[str] = field(
        default_factory=lambda: ["PII", "PersonalData", "DataSensitivity", "DataClassification"]
    )
    allow_new_mutually_exclusive_tags: bool = True
    update_table_description: bool = True
    update_column_descriptions: bool = True
    overwrite_descriptions: bool = False
    enable_sensitive_data_fallbacks: bool = True
    enable_blank_description_fallbacks: bool = True
    sensitive_column_rules: list[dict[str, Any]] = field(default_factory=lambda: list(DEFAULT_SENSITIVE_COLUMN_RULES))
    default_glossary: str = "LLMGenerated"
    default_classification: str = "LLMGenerated"
    dry_run: bool = True
    concurrency: int = 1
    audit_file: str = "logs/llm_schema_enrichment_audit.jsonl"
    table_progress_log_file: str = "logs/llm_schema_enrichment_tables.log"
    skip_completed: bool = True

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> "LLMSchemaEnrichmentSettings":
        load_dotenv()
        path = Path(config_path or os.getenv("LLM_SCHEMA_ENRICH_CONFIG") or DEFAULT_CONFIG_PATH)
        data: dict[str, Any] = {}
        if path.exists():
            with path.open() as handle:
                data = json.load(handle)

        settings = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        settings.openai_api_key_env = os.getenv("LLM_SCHEMA_OPENAI_API_KEY_ENV", settings.openai_api_key_env)
        settings.openai_base_url = os.getenv("LLM_SCHEMA_OPENAI_BASE_URL", settings.openai_base_url)
        settings.openai_model = os.getenv("LLM_SCHEMA_OPENAI_MODEL", settings.openai_model)
        settings.request_timeout_seconds = float(
            os.getenv("LLM_SCHEMA_REQUEST_TIMEOUT_SECONDS", settings.request_timeout_seconds)
        )
        settings.max_output_tokens = int(os.getenv("LLM_SCHEMA_MAX_OUTPUT_TOKENS", settings.max_output_tokens))
        settings.retry_max_output_tokens = int(
            os.getenv("LLM_SCHEMA_RETRY_MAX_OUTPUT_TOKENS", settings.retry_max_output_tokens)
        )
        settings.max_dbt_docs_chars = int(os.getenv("LLM_SCHEMA_MAX_DBT_DOCS_CHARS", settings.max_dbt_docs_chars))
        settings.max_sql_context_chars = int(os.getenv("LLM_SCHEMA_MAX_SQL_CONTEXT_CHARS", settings.max_sql_context_chars))
        settings.bootstrap_tag_catalog_file = os.getenv(
            "LLM_SCHEMA_BOOTSTRAP_TAG_CATALOG_FILE",
            settings.bootstrap_tag_catalog_file,
        )
        settings.max_bootstrap_tag_candidates = int(
            os.getenv("LLM_SCHEMA_MAX_BOOTSTRAP_TAG_CANDIDATES", settings.max_bootstrap_tag_candidates)
        )
        settings.max_columns_per_llm_call = int(
            os.getenv("LLM_SCHEMA_MAX_COLUMNS_PER_LLM_CALL", settings.max_columns_per_llm_call)
        )
        settings.min_confidence = float(os.getenv("LLM_SCHEMA_MIN_CONFIDENCE", settings.min_confidence))
        settings.concurrency = max(1, int(os.getenv("LLM_SCHEMA_CONCURRENCY", settings.concurrency)))
        settings.audit_file = os.getenv("LLM_SCHEMA_AUDIT_FILE", settings.audit_file)
        settings.table_progress_log_file = os.getenv(
            "LLM_SCHEMA_TABLE_PROGRESS_LOG_FILE",
            settings.table_progress_log_file,
        )
        settings.skip_completed = _parse_bool(os.getenv("LLM_SCHEMA_SKIP_COMPLETED"), settings.skip_completed)
        settings.create_missing_glossary_terms = _parse_bool(
            os.getenv("LLM_SCHEMA_CREATE_MISSING_GLOSSARY_TERMS"),
            settings.create_missing_glossary_terms,
        )
        settings.create_missing_tags = _parse_bool(
            os.getenv("LLM_SCHEMA_CREATE_MISSING_TAGS"),
            settings.create_missing_tags,
        )
        mutual_classes = os.getenv("LLM_SCHEMA_MUTUALLY_EXCLUSIVE_TAG_CLASSIFICATIONS")
        if mutual_classes is not None:
            settings.mutually_exclusive_tag_classifications = [
                item.strip() for item in mutual_classes.split(",") if item.strip()
            ]
        settings.allow_new_mutually_exclusive_tags = _parse_bool(
            os.getenv("LLM_SCHEMA_ALLOW_NEW_MUTUALLY_EXCLUSIVE_TAGS"),
            settings.allow_new_mutually_exclusive_tags,
        )
        settings.update_table_description = _parse_bool(
            os.getenv("LLM_SCHEMA_UPDATE_TABLE_DESCRIPTION"),
            settings.update_table_description,
        )
        settings.update_column_descriptions = _parse_bool(
            os.getenv("LLM_SCHEMA_UPDATE_COLUMN_DESCRIPTIONS"),
            settings.update_column_descriptions,
        )
        settings.overwrite_descriptions = _parse_bool(
            os.getenv("LLM_SCHEMA_OVERWRITE_DESCRIPTIONS"),
            settings.overwrite_descriptions,
        )
        settings.enable_sensitive_data_fallbacks = _parse_bool(
            os.getenv("LLM_SCHEMA_ENABLE_SENSITIVE_DATA_FALLBACKS"),
            settings.enable_sensitive_data_fallbacks,
        )
        settings.enable_blank_description_fallbacks = _parse_bool(
            os.getenv("LLM_SCHEMA_ENABLE_BLANK_DESCRIPTION_FALLBACKS"),
            settings.enable_blank_description_fallbacks,
        )
        settings.dry_run = _parse_bool(os.getenv("LLM_SCHEMA_DRY_RUN"), settings.dry_run)
        return settings

    def api_key(self) -> str:
        value = os.getenv(self.openai_api_key_env)
        if not value:
            raise ValueError(f"{self.openai_api_key_env} is required for LLM schema enrichment")
        return value


DEFAULT_SENSITIVE_COLUMN_RULES: tuple[dict[str, Any], ...] = (
    {
        "name": "email_address",
        "tag_fqn": "RetailPersonalData.Email",
        "fallback_tag_fqns": ["PersonalData.Personal", "DataSensitivity.PersonalData"],
        "description": "Email address associated with the record.",
        "encrypted_description": "Encrypted email address associated with the record.",
        "hashed_description": "Hashed email address associated with the record.",
        "tag_description": "Columns containing email addresses or transformed email address identifiers.",
        "reason": "column name or description indicates an email address",
        "name_tokens": ["email"],
        "description_phrases": ["email address", "e-mail address"],
        "exclude_tokens": [
            "flag",
            "indicator",
            "ind",
            "count",
            "cnt",
            "date",
            "time",
            "timestamp",
            "total",
            "send",
            "sent",
            "subject",
            "name",
            "id",
            "campaign",
            "delivered",
            "opened",
            "opens",
            "open",
            "click",
            "clicks",
            "clickthru",
            "clicked",
            "conversion",
            "conversions",
            "rate",
            "revenue",
            "opt",
            "opted",
            "optin",
            "optout",
            "consent",
            "preference",
            "subscription",
            "subscribed",
            "subscribe",
            "unsubscribe",
            "unsubscribes",
            "source",
            "bounce",
            "hard",
            "suppressed",
            "verified",
            "verification",
            "verifications",
            "image",
            "images",
            "confirm",
            "confirmation",
            "conf",
            "eligible",
            "window",
            "status",
            "type",
            "domain",
        ],
    },
    {
        "name": "phone_number",
        "tag_fqn": "RetailPersonalData.Phone",
        "fallback_tag_fqns": ["PersonalData.Personal", "DataSensitivity.PersonalData"],
        "description": "Phone number associated with the record.",
        "encrypted_description": "Encrypted phone number associated with the record.",
        "hashed_description": "Hashed phone number associated with the record.",
        "tag_description": "Columns containing phone numbers or transformed phone number identifiers.",
        "reason": "column name or description indicates a phone number",
        "name_tokens": ["phone", "mobile", "telephone"],
        "description_phrases": ["phone number", "mobile number", "telephone number"],
        "exclude_tokens": [
            "flag",
            "indicator",
            "count",
            "cnt",
            "type",
            "status",
            "ext",
            "extn",
            "extension",
            "unique",
            "sent",
            "send",
            "click",
            "clicked",
            "opt",
            "out",
            "delivered",
            "opens",
            "open",
            "rate",
            "revenue",
            "conversion",
            "conversions",
            "unsubscribe",
            "unsubscribes",
        ],
    },
    {
        "name": "government_identifier",
        "tag_fqn": "SensitivePII.GovernmentIdentifier",
        "fallback_tag_fqns": ["PersonalData.SpecialCategory", "DataSensitivity.SensitivePersonalData"],
        "description": "Government-issued identifier associated with the record.",
        "encrypted_description": "Encrypted government-issued identifier associated with the record.",
        "hashed_description": "Hashed government-issued identifier associated with the record.",
        "tag_description": "Columns containing government-issued personal identifiers.",
        "reason": "column name or description indicates a government-issued identifier",
        "name_tokens": ["ssn", "passport"],
        "description_phrases": ["social security number", "passport number"],
        "exclude_tokens": ["flag", "indicator", "count", "cnt", "type", "status"],
    },
    {
        "name": "date_of_birth",
        "tag_fqn": "RetailPersonalData.DateOfBirth",
        "fallback_tag_fqns": ["PersonalData.SpecialCategory", "DataSensitivity.SensitivePersonalData"],
        "description": "Date of birth associated with the record.",
        "encrypted_description": "Encrypted date of birth associated with the record.",
        "hashed_description": "Hashed date of birth associated with the record.",
        "tag_description": "Columns containing date of birth values.",
        "reason": "column name or description indicates a date of birth",
        "name_tokens": ["dob", "birthdate", "dateofbirth"],
        "description_phrases": ["date of birth", "birth date"],
        "exclude_tokens": ["flag", "indicator", "count", "cnt", "type", "status"],
    },
)
