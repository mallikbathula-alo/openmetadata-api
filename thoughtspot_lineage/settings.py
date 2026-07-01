"""Configuration for ThoughtSpot lineage ingestion."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse, urlunparse

from dotenv import load_dotenv


DEFAULT_CONFIG_PATH = Path("config/thoughtspot_lineage.json")


def _parse_bool(value: str | bool | None, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_list(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [item.strip() for item in value if item and item.strip()]
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_mapping(value: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in value.split(","):
        if not item.strip() or ":" not in item:
            continue
        source, target = item.split(":", 1)
        source = source.strip()
        target = target.strip()
        if source and target:
            mapping[source] = target
    return mapping


def _normalize_host(value: str) -> str:
    cleaned = value.strip()
    parsed = urlparse(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return cleaned.rstrip("/")
    path = "" if parsed.path in {"", "/"} else parsed.path.rstrip("/")
    return urlunparse((parsed.scheme, parsed.netloc, path, "", "", "")).rstrip("/")


def _org_id_from_host_query(value: str) -> int | None:
    parsed = urlparse(value.strip())
    query = parse_qs(parsed.query)
    for key in ("org_id", "orgId", "org"):
        values = query.get(key)
        if not values:
            continue
        try:
            return int(values[0])
        except (TypeError, ValueError):
            return None
    return None


@dataclass
class ThoughtSpotLineageSettings:
    """Settings loaded from JSON plus environment overrides."""

    ts_host: str = ""
    ts_api_token_env: str = "TS_API_TOKEN"
    ts_user_env: str = "TS_USER"
    ts_password_env: str = "TS_PASSWORD"
    ts_secret_key_env: str = "TS_SECRET_KEY"
    ts_org_id: int | None = None
    ts_token_validity_seconds: int = 86400
    ts_verify_ssl: bool = True
    ts_service_name: str = "ThoughtSpot"
    ts_request_timeout_seconds: float = 60.0
    ts_page_size: int = 200
    user_agent: str = "openmetadata-api/thoughtspot-lineage"
    db_service_prefixes: list[str] = field(default_factory=lambda: ["Redshift.dev", "Redshift"])
    schema_aliases: dict[str, str] = field(
        default_factory=lambda: {
            "analytics_gold": "gold",
            "analytics_silver": "silver",
            "analytics_bronze": "bronze",
            "analytics_public": "public",
        }
    )
    create_dashboard_assets: bool = True
    refresh_existing_assets: bool = False
    include_associated_tml: bool = False
    dry_run: bool = True
    concurrency: int = 1
    audit_file: str = "logs/thoughtspot_lineage_audit.jsonl"
    progress_log_file: str = "logs/thoughtspot_lineage_liveboards.log"
    plan_file: str = "logs/thoughtspot_lineage_plan.json"
    skip_completed: bool = True

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> "ThoughtSpotLineageSettings":
        load_dotenv()
        path = Path(config_path or os.getenv("THOUGHTSPOT_LINEAGE_CONFIG") or DEFAULT_CONFIG_PATH)
        data: dict[str, Any] = {}
        if path.exists():
            with path.open() as handle:
                data = json.load(handle)

        settings = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        raw_ts_host = os.getenv("TS_HOST", settings.ts_host)
        settings.ts_host = _normalize_host(raw_ts_host)
        settings.ts_api_token_env = os.getenv("TS_API_TOKEN_ENV", settings.ts_api_token_env)
        settings.ts_user_env = os.getenv("TS_USER_ENV", settings.ts_user_env)
        settings.ts_password_env = os.getenv("TS_PASSWORD_ENV", settings.ts_password_env)
        settings.ts_secret_key_env = os.getenv("TS_SECRET_KEY_ENV", settings.ts_secret_key_env)
        org_id = os.getenv("TS_ORG_ID") or os.getenv("TS_ORG_IDENTIFIER")
        if org_id:
            settings.ts_org_id = int(org_id)
        elif raw_ts_host:
            host_org_id = _org_id_from_host_query(raw_ts_host)
            if host_org_id is not None:
                settings.ts_org_id = host_org_id
        settings.ts_token_validity_seconds = int(
            os.getenv("TS_TOKEN_VALIDITY_SECONDS", settings.ts_token_validity_seconds)
        )
        settings.ts_verify_ssl = _parse_bool(os.getenv("TS_VERIFY_SSL"), settings.ts_verify_ssl)
        settings.ts_service_name = os.getenv("TS_SERVICE_NAME", settings.ts_service_name)
        settings.ts_request_timeout_seconds = float(
            os.getenv("TS_REQUEST_TIMEOUT_SECONDS", settings.ts_request_timeout_seconds)
        )
        settings.ts_page_size = int(os.getenv("TS_PAGE_SIZE", settings.ts_page_size))
        settings.user_agent = os.getenv("THOUGHTSPOT_LINEAGE_USER_AGENT", settings.user_agent)
        prefixes = os.getenv("THOUGHTSPOT_LINEAGE_DB_SERVICE_PREFIXES")
        if prefixes is not None:
            settings.db_service_prefixes = _parse_list(prefixes)
        schema_aliases = os.getenv("THOUGHTSPOT_LINEAGE_SCHEMA_ALIASES")
        if schema_aliases:
            settings.schema_aliases = _parse_mapping(schema_aliases)
        settings.create_dashboard_assets = _parse_bool(
            os.getenv("THOUGHTSPOT_LINEAGE_CREATE_DASHBOARD_ASSETS"),
            settings.create_dashboard_assets,
        )
        settings.refresh_existing_assets = _parse_bool(
            os.getenv("THOUGHTSPOT_LINEAGE_REFRESH_EXISTING_ASSETS"),
            settings.refresh_existing_assets,
        )
        settings.include_associated_tml = _parse_bool(
            os.getenv("THOUGHTSPOT_LINEAGE_INCLUDE_ASSOCIATED_TML"),
            settings.include_associated_tml,
        )
        settings.dry_run = _parse_bool(os.getenv("THOUGHTSPOT_LINEAGE_DRY_RUN"), settings.dry_run)
        settings.concurrency = max(1, int(os.getenv("THOUGHTSPOT_LINEAGE_CONCURRENCY", settings.concurrency)))
        settings.audit_file = os.getenv("THOUGHTSPOT_LINEAGE_AUDIT_FILE", settings.audit_file)
        settings.progress_log_file = os.getenv("THOUGHTSPOT_LINEAGE_PROGRESS_LOG_FILE", settings.progress_log_file)
        settings.plan_file = os.getenv("THOUGHTSPOT_LINEAGE_PLAN_FILE", settings.plan_file)
        settings.skip_completed = _parse_bool(os.getenv("THOUGHTSPOT_LINEAGE_SKIP_COMPLETED"), settings.skip_completed)
        return settings

    def api_token(self) -> str | None:
        token = os.getenv(self.ts_api_token_env)
        return token.strip() if token and token.strip() else None

    def username_password(self) -> tuple[str | None, str | None]:
        username = os.getenv(self.ts_user_env)
        password = os.getenv(self.ts_password_env)
        return (
            username.strip() if username and username.strip() else None,
            password.strip() if password and password.strip() else None,
        )

    def username_secret_key(self) -> tuple[str | None, str | None]:
        username = os.getenv(self.ts_user_env)
        secret_key = os.getenv(self.ts_secret_key_env)
        return (
            username.strip() if username and username.strip() else None,
            secret_key.strip() if secret_key and secret_key.strip() else None,
        )

    def validate(self) -> None:
        if not self.ts_host:
            raise ValueError("TS_HOST is required for ThoughtSpot lineage ingestion")
        username, password = self.username_password()
        secret_username, secret_key = self.username_secret_key()
        if not self.api_token() and not (username and password) and not (secret_username and secret_key):
            raise ValueError(
                f"Either {self.ts_api_token_env}, both {self.ts_user_env}/{self.ts_password_env}, "
                f"or both {self.ts_user_env}/{self.ts_secret_key_env} are required"
            )
        if not self.db_service_prefixes:
            raise ValueError("At least one OpenMetadata database service prefix is required")
