"""
Tests for src/config.py – configuration loading and validation.
"""
import os
import pytest
from unittest.mock import patch

from src.config import (
    _parse_bool,
    _parse_list,
    SDMProxyConfig,
    OpenMetadataConfig,
    RetryConfig,
    PaginationConfig,
    EnrichmentConfig,
    AgentConfig,
)


# ---------------------------------------------------------------------------
# _parse_bool
# ---------------------------------------------------------------------------

class TestParseBool:
    @pytest.mark.parametrize("value", ["true", "True", "TRUE", "1", "yes", "on"])
    def test_truthy_values(self, value):
        assert _parse_bool(value) is True

    @pytest.mark.parametrize("value", ["false", "False", "FALSE", "0", "no", "off", ""])
    def test_falsy_values(self, value):
        assert _parse_bool(value) is False


# ---------------------------------------------------------------------------
# _parse_list
# ---------------------------------------------------------------------------

class TestParseList:
    def test_comma_separated(self):
        assert _parse_list("tables,dashboards,pipelines") == ["tables", "dashboards", "pipelines"]

    def test_strips_whitespace(self):
        assert _parse_list(" tables , dashboards ") == ["tables", "dashboards"]

    def test_empty_string_returns_empty(self):
        assert _parse_list("") == []

    def test_single_item(self):
        assert _parse_list("tables") == ["tables"]

    def test_trailing_comma_ignored(self):
        assert _parse_list("tables,") == ["tables"]


# ---------------------------------------------------------------------------
# SDMProxyConfig
# ---------------------------------------------------------------------------

class TestSDMProxyConfig:
    def test_get_proxy_headers_with_token(self):
        cfg = SDMProxyConfig(base_url="https://proxy", auth_token="my-token")
        assert cfg.get_proxy_headers() == {"X-SDM-Auth-Token": "my-token"}

    def test_get_proxy_headers_without_token(self):
        cfg = SDMProxyConfig(base_url="https://proxy", auth_token=None)
        assert cfg.get_proxy_headers() == {}

    def test_custom_auth_header_name(self):
        cfg = SDMProxyConfig(
            base_url="https://proxy",
            auth_token="tok",
            auth_header="X-Custom-Header",
        )
        assert "X-Custom-Header" in cfg.get_proxy_headers()


# ---------------------------------------------------------------------------
# OpenMetadataConfig
# ---------------------------------------------------------------------------

class TestOpenMetadataConfig:
    def test_get_auth_headers_jwt(self):
        cfg = OpenMetadataConfig(server_url="https://om", jwt_token="jwt-abc")
        assert cfg.get_auth_headers() == {"Authorization": "Bearer jwt-abc"}

    def test_get_auth_headers_api_key_fallback(self):
        cfg = OpenMetadataConfig(server_url="https://om", api_key="apikey-123")
        assert cfg.get_auth_headers() == {"Authorization": "Bearer apikey-123"}

    def test_jwt_takes_precedence_over_api_key(self):
        cfg = OpenMetadataConfig(
            server_url="https://om", jwt_token="jwt-abc", api_key="apikey-123"
        )
        assert cfg.get_auth_headers()["Authorization"] == "Bearer jwt-abc"

    def test_missing_auth_raises(self):
        cfg = OpenMetadataConfig(server_url="https://om")
        with pytest.raises(ValueError):
            cfg.get_auth_headers()

    def test_get_api_endpoint(self):
        cfg = OpenMetadataConfig(server_url="https://om", jwt_token="t")
        assert cfg.get_api_endpoint("tables") == "/api/v1/tables"

    def test_get_api_endpoint_strips_leading_slash(self):
        cfg = OpenMetadataConfig(server_url="https://om", jwt_token="t")
        assert cfg.get_api_endpoint("/tables") == "/api/v1/tables"

    def test_get_api_endpoint_nested_path(self):
        cfg = OpenMetadataConfig(server_url="https://om", jwt_token="t")
        assert cfg.get_api_endpoint("users/admin") == "/api/v1/users/admin"


# ---------------------------------------------------------------------------
# AgentConfig.load_from_env
# ---------------------------------------------------------------------------

MINIMAL_ENV = {
    "SDM_PROXY_BASE_URL": "https://sdm.example.com",
    "OM_SERVER_URL": "https://om.example.com",
    "OM_JWT_TOKEN": "test-jwt",
}


def _load_with_env(env: dict):
    """Load config with a clean env, blocking python-dotenv from reading the real .env."""
    with patch("src.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
        return AgentConfig.load_from_env()


class TestAgentConfigLoadFromEnv:
    def test_loads_minimal_config(self):
        cfg = _load_with_env(MINIMAL_ENV)
        assert cfg.sdm_proxy.base_url == "https://sdm.example.com"
        assert cfg.openmetadata.server_url == "https://om.example.com"
        assert cfg.openmetadata.jwt_token == "test-jwt"

    def test_missing_sdm_url_raises(self):
        env = {k: v for k, v in MINIMAL_ENV.items() if k != "SDM_PROXY_BASE_URL"}
        with pytest.raises(ValueError, match="SDM_PROXY_BASE_URL"):
            _load_with_env(env)

    def test_missing_om_url_raises(self):
        env = {k: v for k, v in MINIMAL_ENV.items() if k != "OM_SERVER_URL"}
        with pytest.raises(ValueError, match="OM_SERVER_URL"):
            _load_with_env(env)

    def test_missing_auth_raises(self):
        env = {k: v for k, v in MINIMAL_ENV.items() if k != "OM_JWT_TOKEN"}
        with pytest.raises(ValueError, match="OM_JWT_TOKEN|OM_API_KEY"):
            _load_with_env(env)

    def test_strips_trailing_slash_from_urls(self):
        cfg = _load_with_env({**MINIMAL_ENV, "SDM_PROXY_BASE_URL": "https://sdm.example.com/"})
        assert not cfg.sdm_proxy.base_url.endswith("/")

    def test_dry_run_flag(self):
        cfg = _load_with_env({**MINIMAL_ENV, "DRY_RUN": "true"})
        assert cfg.enrichment.dry_run is True

    def test_pagination_limit(self):
        cfg = _load_with_env({**MINIMAL_ENV, "PAGINATION_LIMIT": "250"})
        assert cfg.pagination.limit == 250

    def test_default_asset_types(self):
        cfg = _load_with_env(MINIMAL_ENV)
        assert "tables" in cfg.enrichment.asset_types

    def test_custom_asset_types(self):
        cfg = _load_with_env({**MINIMAL_ENV, "ENRICHMENT_ASSET_TYPES": "tables,dashboards"})
        assert cfg.enrichment.asset_types == ["tables", "dashboards"]


# ---------------------------------------------------------------------------
# AgentConfig.validate
# ---------------------------------------------------------------------------

class TestAgentConfigValidate:
    def test_no_warnings_for_clean_config(self, agent_config):
        warnings = agent_config.validate()
        assert warnings == []

    def test_warns_when_ssl_verify_disabled(self, agent_config):
        agent_config.sdm_proxy.ssl_verify = False
        assert any("SSL" in w for w in agent_config.validate())

    def test_warns_on_dry_run(self, agent_config):
        agent_config.enrichment.dry_run = True
        assert any("dry run" in w.lower() for w in agent_config.validate())

    def test_warns_on_api_key_auth(self, agent_config):
        agent_config.openmetadata.jwt_token = None
        agent_config.openmetadata.api_key = "key"
        assert any("API key" in w for w in agent_config.validate())

    def test_warns_on_missing_glossary_file(self, agent_config, tmp_path):
        agent_config.enrichment.glossary_mappings_file = str(tmp_path / "nonexistent.json")
        warnings = agent_config.validate()
        assert any("Glossary" in w for w in warnings)

    def test_warns_on_missing_custom_properties_file(self, agent_config, tmp_path):
        agent_config.enrichment.custom_properties_file = str(tmp_path / "nonexistent.json")
        warnings = agent_config.validate()
        assert any("Custom properties" in w for w in warnings)
