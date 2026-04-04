"""
OpenMetadata Enrichment Agent - Main Package
=============================================

This package provides a Python agent for enriching metadata assets in
OpenMetadata via an SDM (StringDM) proxy.

Quick Start:
-----------
    from om_enrichment_agent import EnrichmentAgent, AgentConfig
    
    # Load config from environment
    config = AgentConfig.load_from_env()
    
    # Create and run agent
    with EnrichmentAgent(config) as agent:
        agent.run()

Components:
----------
- config: Configuration management from environment variables
- http_client: Proxy-aware HTTP client with retry logic
- discovery: Asset discovery with pagination
- enrichment: Metadata enrichment operations
- logging_module: Structured JSON logging
- agent: Main orchestration
"""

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

from .discovery import (
    AssetDiscovery,
    AssetType,
    DiscoveredAsset,
    EntityReference,
    TagLabel,
    create_discovery
)

from .enrichment import (
    MetadataEnricher,
    EnrichmentResult,
    PatchOp,
    PatchOperation,
    create_enricher
)

from .asset_provisioner import (
    AssetProvisioner,
    ProvisionResult,
    create_provisioner
)

from .agent import (
    EnrichmentAgent,
    EnrichmentSummary
)

# LLM-powered enrichment (optional - requires anthropic package)
try:
    from .llm_enrichment import (
        LLMEnricher,
        LLMConfig,
        TableEnrichment,
        ColumnEnrichment,
        SensitivityLevel,
        create_llm_enricher
    )
    LLM_AVAILABLE = True
except ImportError:
    LLM_AVAILABLE = False

__version__ = "1.0.0"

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
    # Discovery
    "AssetDiscovery",
    "AssetType",
    "DiscoveredAsset",
    "EntityReference",
    "TagLabel",
    "create_discovery",
    # Enrichment
    "MetadataEnricher",
    "EnrichmentResult",
    "PatchOp",
    "PatchOperation",
    "create_enricher",
    # Asset Provisioner
    "AssetProvisioner",
    "ProvisionResult",
    "create_provisioner",
    # Agent
    "EnrichmentAgent",
    "EnrichmentSummary",
    # LLM Enrichment (optional)
    "LLM_AVAILABLE",
    "LLMEnricher",
    "LLMConfig",
    "TableEnrichment",
    "ColumnEnrichment",
    "SensitivityLevel",
    "create_llm_enricher",
]
