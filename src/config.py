"""
OpenMetadata Enrichment Agent - Configuration Module
=====================================================

This module handles loading and validating configuration from environment variables.
All sensitive credentials (tokens, keys) are loaded from env vars - never hardcoded.

Key OpenMetadata Concepts:
-------------------------
- JWT Token: A JSON Web Token generated from OM's Bot settings for API authentication
- API Key: Alternative auth method; simpler but less secure than JWT
- FQN (Fully Qualified Name): Unique identifier for any OM entity, e.g.:
    - Table: "service.database.schema.tableName"
    - Dashboard: "service.dashboardName"
    - User: "userName" or "domain.userName"
"""

import os
from dataclasses import dataclass, field
from typing import Optional, List
from pathlib import Path
from dotenv import load_dotenv


def _parse_bool(value: str) -> bool:
    """Parse string to boolean, handling common truthy/falsy values."""
    return value.lower() in ('true', '1', 'yes', 'on')


def _parse_list(value: str) -> List[str]:
    """Parse comma-separated string into list, stripping whitespace."""
    if not value:
        return []
    return [item.strip() for item in value.split(',') if item.strip()]


@dataclass
class SDMProxyConfig:
    """
    StringDM Proxy Configuration.
    
    SDM (StringDM) acts as a security gateway between your application and OpenMetadata.
    It handles:
    - SSL termination (decrypts HTTPS, may re-encrypt before forwarding)
    - Authentication injection (adds auth headers to outbound requests)
    - Request logging and auditing
    - Rate limiting and circuit breaking
    
    All HTTP requests to OpenMetadata must route through this proxy endpoint.
    """
    
    # Base URL of the SDM proxy (e.g., https://sdm-proxy.company.com:8443)
    base_url: str
    
    # HTTP proxy URL for routing requests (e.g., http://127.0.0.1:65230)
    http_proxy: Optional[str] = None
    
    # Auth token for authenticating TO the SDM proxy itself
    # This is separate from OM authentication
    auth_token: Optional[str] = None
    
    # HTTP header name to pass the SDM auth token
    auth_header: str = "X-SDM-Auth-Token"
    
    # Path to CA certificate bundle for SSL verification
    # Necessary when SDM uses self-signed or internal CA certificates
    ssl_ca_bundle: Optional[str] = None
    
    # Whether to verify SSL certificates (should be True in production!)
    ssl_verify: bool = True
    
    def get_proxy_headers(self) -> dict:
        """Build headers required for SDM proxy authentication."""
        headers = {}
        if self.auth_token:
            headers[self.auth_header] = self.auth_token
        return headers


@dataclass
class OpenMetadataConfig:
    """
    OpenMetadata Server Configuration.
    
    OM API Structure:
    - Base URL: https://om-server:8585/api
    - Version: v1 (current stable)
    - Endpoints follow pattern: /api/v1/{entity_type}/{entity_id_or_fqn}
    
    Authentication:
    - JWT: Preferred, uses RS256 signed tokens from OM Bots
    - API Key: Simpler alternative, stored as plain string
    
    The JWT/API Key is sent via Authorization header as "Bearer <token>"
    """
    
    # OM server URL (actual destination, used for path construction)
    server_url: str
    
    # JWT token for OM API authentication (preferred method)
    jwt_token: Optional[str] = None
    
    # API key alternative (use one or the other, not both)
    api_key: Optional[str] = None
    
    # API version string
    api_version: str = "v1"
    
    def get_auth_headers(self) -> dict:
        """
        Build authentication headers for OM API calls.
        
        OM expects: Authorization: Bearer <jwt_or_api_key>
        """
        token = self.jwt_token or self.api_key
        if not token:
            raise ValueError("Either jwt_token or api_key must be provided")
        return {"Authorization": f"Bearer {token}"}
    
    def get_api_endpoint(self, path: str) -> str:
        """
        Construct full API endpoint path.
        
        Args:
            path: Relative path like "tables" or "users/admin"
            
        Returns:
            Full path like "/api/v1/tables"
        """
        # Normalize path (remove leading slash if present)
        path = path.lstrip('/')
        return f"/api/{self.api_version}/{path}"


@dataclass
class RetryConfig:
    """
    Retry configuration with exponential backoff.
    
    Exponential backoff formula: wait_time = base * (multiplier ^ attempt_number)
    With jitter added to prevent thundering herd problem.
    
    This handles transient failures like:
    - Network timeouts
    - 429 Rate Limit responses (with Retry-After header support)
    - 503 Service Unavailable
    """
    
    max_attempts: int = 5
    backoff_multiplier: float = 2.0
    max_wait_seconds: float = 60.0
    initial_wait_seconds: float = 1.0


@dataclass
class PaginationConfig:
    """
    Pagination settings for asset discovery.
    
    OM uses offset-based pagination for list endpoints:
    - GET /api/v1/tables?limit=100&offset=0  (first page)
    - GET /api/v1/tables?limit=100&offset=100  (second page)
    
    The response includes a 'paging' object with 'after' cursor
    for cursor-based pagination on some endpoints.
    """
    
    # Number of records per page (max typically 1000)
    limit: int = 100
    
    # Maximum total records to fetch (None = no limit)
    max_records: Optional[int] = None


@dataclass
class LoggingConfig:
    """Logging configuration for structured audit logs."""
    
    level: str = "INFO"
    format: str = "json"  # "json" or "text"
    file_path: Optional[str] = None


@dataclass 
class EnrichmentConfig:
    """
    Configuration for metadata enrichment operations.
    
    OM Entity References:
    - Owners, tags, glossary terms are linked via EntityReference objects
    - EntityReference contains: id (UUID), type (entity type), name, and fullyQualifiedName
    - When adding owners/tags, you reference existing entities by their FQN or ID
    """
    
    # Asset types to discover and enrich
    asset_types: List[str] = field(default_factory=lambda: ["tables"])
    
    # Default owner FQN to assign (e.g., "Engineering" for a team)
    default_owner_fqn: Optional[str] = None
    
    # Default tags to apply (list of tag FQNs like "PII.Sensitive")
    default_tags: List[str] = field(default_factory=list)
    
    # Path to JSON file with glossary term mappings
    glossary_mappings_file: Optional[str] = None
    
    # Path to JSON file with custom property definitions
    custom_properties_file: Optional[str] = None
    
    # Dry run mode - simulate without making changes
    dry_run: bool = False


@dataclass
class AgentConfig:
    """
    Complete agent configuration aggregating all sub-configs.
    
    This is the main configuration object passed throughout the agent.
    All values are loaded from environment variables via load_from_env().
    """
    
    sdm_proxy: SDMProxyConfig
    openmetadata: OpenMetadataConfig
    retry: RetryConfig
    pagination: PaginationConfig
    logging: LoggingConfig
    enrichment: EnrichmentConfig
    request_timeout_seconds: float = 30.0
    
    @classmethod
    def load_from_env(cls, dotenv_path: Optional[str] = None) -> 'AgentConfig':
        """
        Load complete configuration from environment variables.
        
        Args:
            dotenv_path: Optional path to .env file (auto-detected if None)
            
        Returns:
            Fully populated AgentConfig instance
            
        Raises:
            ValueError: If required environment variables are missing
        """
        # Load .env file if it exists
        if dotenv_path:
            load_dotenv(dotenv_path)
        else:
            load_dotenv()  # Auto-find .env in current/parent directories
        
        # Validate required variables
        required_vars = ['SDM_PROXY_BASE_URL', 'OM_SERVER_URL']
        missing = [var for var in required_vars if not os.getenv(var)]
        if missing:
            raise ValueError(f"Missing required environment variables: {missing}")
        
        # Must have either JWT or API key
        if not os.getenv('OM_JWT_TOKEN') and not os.getenv('OM_API_KEY'):
            raise ValueError("Either OM_JWT_TOKEN or OM_API_KEY must be set")
        
        # Build configuration objects
        sdm_config = SDMProxyConfig(
            base_url=os.getenv('SDM_PROXY_BASE_URL', '').rstrip('/'),
            http_proxy=os.getenv('SDM_HTTP_PROXY'),
            auth_token=os.getenv('SDM_PROXY_AUTH_TOKEN'),
            auth_header=os.getenv('SDM_PROXY_AUTH_HEADER', 'X-SDM-Auth-Token'),
            ssl_ca_bundle=os.getenv('SDM_SSL_CA_BUNDLE'),
            ssl_verify=_parse_bool(os.getenv('SDM_SSL_VERIFY', 'true'))
        )
        
        om_config = OpenMetadataConfig(
            server_url=os.getenv('OM_SERVER_URL', '').rstrip('/'),
            jwt_token=os.getenv('OM_JWT_TOKEN'),
            api_key=os.getenv('OM_API_KEY'),
            api_version=os.getenv('OM_API_VERSION', 'v1')
        )
        
        retry_config = RetryConfig(
            max_attempts=int(os.getenv('MAX_RETRY_ATTEMPTS', '5')),
            backoff_multiplier=float(os.getenv('RETRY_BACKOFF_MULTIPLIER', '2')),
            max_wait_seconds=float(os.getenv('RETRY_MAX_WAIT_SECONDS', '60'))
        )
        
        pagination_config = PaginationConfig(
            limit=int(os.getenv('PAGINATION_LIMIT', '100'))
        )
        
        logging_config = LoggingConfig(
            level=os.getenv('LOG_LEVEL', 'INFO').upper(),
            format=os.getenv('LOG_FORMAT', 'json').lower(),
            file_path=os.getenv('LOG_FILE_PATH')
        )
        
        enrichment_config = EnrichmentConfig(
            asset_types=_parse_list(os.getenv('ENRICHMENT_ASSET_TYPES', 'tables')),
            default_owner_fqn=os.getenv('DEFAULT_OWNER_FQN') or None,
            default_tags=_parse_list(os.getenv('DEFAULT_TAGS', '')),
            glossary_mappings_file=os.getenv('GLOSSARY_MAPPINGS_FILE'),
            custom_properties_file=os.getenv('CUSTOM_PROPERTIES_FILE'),
            dry_run=_parse_bool(os.getenv('DRY_RUN', 'false'))
        )
        
        return cls(
            sdm_proxy=sdm_config,
            openmetadata=om_config,
            retry=retry_config,
            pagination=pagination_config,
            logging=logging_config,
            enrichment=enrichment_config,
            request_timeout_seconds=float(os.getenv('REQUEST_TIMEOUT_SECONDS', '30'))
        )
    
    def validate(self) -> List[str]:
        """
        Validate configuration and return list of warnings/issues.
        
        Returns:
            List of warning messages (empty list = all good)
        """
        warnings = []
        
        if not self.sdm_proxy.ssl_verify:
            warnings.append("SSL verification is disabled - NOT recommended for production!")
        
        if self.enrichment.dry_run:
            warnings.append("Dry run mode enabled - no changes will be made")
        
        if self.openmetadata.api_key and not self.openmetadata.jwt_token:
            warnings.append("Using API key auth - JWT is more secure")
        
        # Check file paths exist
        if self.enrichment.glossary_mappings_file:
            if not Path(self.enrichment.glossary_mappings_file).exists():
                warnings.append(f"Glossary mappings file not found: {self.enrichment.glossary_mappings_file}")
        
        if self.enrichment.custom_properties_file:
            if not Path(self.enrichment.custom_properties_file).exists():
                warnings.append(f"Custom properties file not found: {self.enrichment.custom_properties_file}")
        
        return warnings
