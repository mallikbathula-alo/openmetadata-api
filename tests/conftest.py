"""
Shared fixtures for the OpenMetadata enrichment agent test suite.
"""
import pytest
from unittest.mock import MagicMock, patch
from dataclasses import dataclass
from typing import Optional

from src.config import (
    AgentConfig,
    SDMProxyConfig,
    OpenMetadataConfig,
    RetryConfig,
    PaginationConfig,
    LoggingConfig,
    EnrichmentConfig,
)
from src.http_client import APIResponse, ProxyAwareClient
from src.discovery import AssetType, DiscoveredAsset, EntityReference, TagLabel
from src.logging_module import EnrichmentLogger


# ---------------------------------------------------------------------------
# Config fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sdm_config():
    return SDMProxyConfig(
        base_url="https://sdm-proxy.example.com:8443",
        auth_token="test-sdm-token",
        auth_header="X-SDM-Auth-Token",
        ssl_verify=True,
    )


@pytest.fixture
def om_config():
    return OpenMetadataConfig(
        server_url="https://om-server.example.com:8585",
        jwt_token="test-jwt-token",
        api_version="v1",
    )


@pytest.fixture
def agent_config(sdm_config, om_config):
    return AgentConfig(
        sdm_proxy=sdm_config,
        openmetadata=om_config,
        retry=RetryConfig(max_attempts=1, backoff_multiplier=1.0, max_wait_seconds=1.0),
        pagination=PaginationConfig(limit=10),
        logging=LoggingConfig(level="DEBUG", format="text"),
        enrichment=EnrichmentConfig(asset_types=["tables"], dry_run=False),
        request_timeout_seconds=5.0,
    )


# ---------------------------------------------------------------------------
# HTTP / Logger mocks
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_logger():
    logger = MagicMock(spec=EnrichmentLogger)
    logger._logger = MagicMock()
    return logger


@pytest.fixture
def mock_client(agent_config, mock_logger):
    """ProxyAwareClient with the underlying httpx.Client replaced by a mock."""
    client = ProxyAwareClient(agent_config, mock_logger)
    client._client = MagicMock()
    return client


# ---------------------------------------------------------------------------
# Asset fixtures
# ---------------------------------------------------------------------------

def make_api_table_response(**overrides):
    """Return a minimal OM API table payload."""
    data = {
        "id": "aaaaaaaa-0000-0000-0000-000000000001",
        "name": "orders",
        "fullyQualifiedName": "mysql_prod.ecommerce.public.orders",
        "description": None,
        "tags": [],
        "owner": None,
        "service": {"name": "mysql_prod", "type": "databaseService"},
        "database": {"name": "ecommerce"},
        "databaseSchema": {"name": "public"},
        "columns": [],
        "version": 0.1,
        "glossaryTerms": [],
    }
    data.update(overrides)
    return data


@pytest.fixture
def sample_table_data():
    return make_api_table_response()


@pytest.fixture
def sample_asset(sample_table_data):
    return DiscoveredAsset.from_api_response(sample_table_data, AssetType.TABLES)


def make_api_response(data, status_code=200):
    """Build an APIResponse wrapping the given dict."""
    return APIResponse(
        status_code=status_code,
        data=data,
        headers={},
        raw_text="",
    )
