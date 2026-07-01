"""Shared OpenMetadata API plumbing for enrichment modules."""

from .config import (
    AgentConfig,
    SDMProxyConfig,
    OpenMetadataConfig,
    RetryConfig,
    PaginationConfig,
    LoggingConfig,
    EnrichmentConfig
)

from .logging_module import (
    EnrichmentLogger,
    EnrichmentLogRecord,
    get_logger,
    initialize_logger
)

from .http_client import (
    ProxyAwareClient,
    APIResponse,
    OMAPIError,
    AuthenticationError,
    AuthorizationError,
    NotFoundError,
    RateLimitError,
    ServerError,
    ProxyError,
    create_client
)

from .asset_provisioner import (
    AssetProvisioner,
    ProvisionResult,
    create_provisioner
)

__version__ = "2.0.0"

__all__ = [
    # Config
    "AgentConfig",
    "SDMProxyConfig", 
    "OpenMetadataConfig",
    "RetryConfig",
    "PaginationConfig",
    "LoggingConfig",
    "EnrichmentConfig",
    # Logging
    "EnrichmentLogger",
    "EnrichmentLogRecord",
    "get_logger",
    "initialize_logger",
    # HTTP Client
    "ProxyAwareClient",
    "APIResponse",
    "OMAPIError",
    "AuthenticationError",
    "AuthorizationError",
    "NotFoundError",
    "RateLimitError",
    "ServerError",
    "ProxyError",
    "create_client",
    # Asset Provisioner
    "AssetProvisioner",
    "ProvisionResult",
    "create_provisioner",
]
