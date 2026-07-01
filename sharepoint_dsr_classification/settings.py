"""Configuration for SharePoint DSR classification."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .models import SharePointTarget


DEFAULT_CONFIG_PATH = Path("config/sharepoint_dsr_classification.json")


def _parse_bool(value: str | bool | None, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(value: str | None, default: list[str]) -> list[str]:
    if value is None:
        return default
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass
class SharePointDSRSettings:
    """Settings loaded from JSON and environment variables."""

    graph_tenant_id_env: str = "MS_TENANT_ID"
    graph_client_id_env: str = "MS_CLIENT_ID"
    graph_client_secret_env: str = "MS_CLIENT_SECRET"
    graph_base_url: str = "https://graph.microsoft.com/v1.0"
    openai_api_key_env: str = "OPENAI_API_KEY"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-5.4-mini"
    targets: list[SharePointTarget] = field(default_factory=list)
    allowed_extensions: list[str] = field(default_factory=lambda: ["pdf", "docx", "xlsx", "pptx"])
    document_globs: list[str] = field(default_factory=list)
    max_documents: int | None = None
    max_text_chars: int = 18000
    max_llm_chars: int = 6000
    max_evidence_snippets: int = 12
    min_confidence: float = 0.70
    dry_run: bool = True
    concurrency: int = 1
    local_only: bool = False
    publish_to_om: bool = True
    om_storage_service_name: str = "sharepoint"
    om_storage_service_display_name: str = "SharePoint"
    default_dsr_glossary: str = "DSR"
    default_dsr_classification: str = "DSR"
    audit_file: str = "logs/sharepoint_dsr_audit.jsonl"
    document_progress_log_file: str = "logs/sharepoint_dsr_documents.log"
    results_file: str = "logs/sharepoint_dsr_results.jsonl"
    skip_completed: bool = True

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> "SharePointDSRSettings":
        load_dotenv()
        path = Path(config_path or os.getenv("SHAREPOINT_DSR_CONFIG") or DEFAULT_CONFIG_PATH)
        data: dict[str, Any] = {}
        if path.exists():
            with path.open() as handle:
                data = json.load(handle)

        target_rows = data.pop("targets", [])
        settings = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        settings.targets = [
            SharePointTarget(
                site_url=row["site_url"],
                drive_name=row.get("drive_name"),
                folder_path=row.get("folder_path", ""),
            )
            for row in target_rows
        ]

        settings.openai_model = os.getenv("SHAREPOINT_DSR_OPENAI_MODEL", settings.openai_model)
        settings.concurrency = max(1, int(os.getenv("SHAREPOINT_DSR_CONCURRENCY", settings.concurrency)))
        settings.max_documents = _optional_int(os.getenv("SHAREPOINT_DSR_MAX_DOCUMENTS"), settings.max_documents)
        settings.max_text_chars = int(os.getenv("SHAREPOINT_DSR_MAX_TEXT_CHARS", settings.max_text_chars))
        settings.max_llm_chars = int(os.getenv("SHAREPOINT_DSR_MAX_LLM_CHARS", settings.max_llm_chars))
        settings.document_globs = _parse_csv(os.getenv("SHAREPOINT_DSR_DOCUMENT_GLOBS"), settings.document_globs)
        settings.dry_run = _parse_bool(os.getenv("SHAREPOINT_DSR_DRY_RUN"), settings.dry_run)
        settings.local_only = _parse_bool(os.getenv("SHAREPOINT_DSR_LOCAL_ONLY"), settings.local_only)
        settings.publish_to_om = _parse_bool(os.getenv("SHAREPOINT_DSR_PUBLISH_TO_OM"), settings.publish_to_om)
        settings.audit_file = os.getenv("SHAREPOINT_DSR_AUDIT_FILE", settings.audit_file)
        settings.document_progress_log_file = os.getenv(
            "SHAREPOINT_DSR_DOCUMENT_PROGRESS_LOG_FILE",
            settings.document_progress_log_file,
        )
        settings.results_file = os.getenv("SHAREPOINT_DSR_RESULTS_FILE", settings.results_file)
        settings.skip_completed = _parse_bool(os.getenv("SHAREPOINT_DSR_SKIP_COMPLETED"), settings.skip_completed)
        return settings

    def graph_credentials(self) -> tuple[str, str, str]:
        tenant_id = os.getenv(self.graph_tenant_id_env)
        client_id = os.getenv(self.graph_client_id_env)
        client_secret = os.getenv(self.graph_client_secret_env)
        missing = [
            name
            for name, value in [
                (self.graph_tenant_id_env, tenant_id),
                (self.graph_client_id_env, client_id),
                (self.graph_client_secret_env, client_secret),
            ]
            if not value
        ]
        if missing:
            raise ValueError(f"Missing Microsoft Graph env vars: {', '.join(missing)}")
        return tenant_id or "", client_id or "", client_secret or ""

    def openai_api_key(self) -> str:
        key = os.getenv(self.openai_api_key_env)
        if not key:
            raise ValueError(f"{self.openai_api_key_env} is required unless --local-only is set")
        return key


def _optional_int(value: str | None, default: int | None) -> int | None:
    if value is None or value == "":
        return default
    return int(value)
