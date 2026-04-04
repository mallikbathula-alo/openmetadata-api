"""
OpenMetadata Enrichment Agent - Asset Discovery Module
=======================================================

This module handles discovering and listing metadata assets from OpenMetadata.
It supports pagination for large catalogs and multiple asset types.

OM Entity Types:
---------------
OpenMetadata organizes metadata into entity types. The main ones are:

- Tables: Database tables (most common) - /api/v1/tables
- Dashboards: BI dashboards (Looker, Tableau, etc.) - /api/v1/dashboards
- Pipelines: Data pipelines (Airflow, etc.) - /api/v1/pipelines  
- Topics: Streaming topics (Kafka, etc.) - /api/v1/topics
- MLModels: Machine learning models - /api/v1/mlmodels
- Containers: Storage containers (S3 buckets, etc.) - /api/v1/containers

FQN (Fully Qualified Name) Format:
----------------------------------
Each entity has a unique FQN that encodes its location in the hierarchy:

- Table: {service}.{database}.{schema}.{tableName}
  Example: "snowflake_prod.analytics.public.user_events"
  
- Dashboard: {service}.{dashboardName}
  Example: "looker_prod.executive_dashboard"
  
- Pipeline: {service}.{pipelineName}
  Example: "airflow_prod.daily_etl"

The FQN is used in API paths and for referencing related entities.

Pagination:
-----------
OM uses cursor-based pagination with 'after' parameter:
- First request: GET /api/v1/tables?limit=100
- Response includes: {"data": [...], "paging": {"after": "cursor_string"}}
- Next request: GET /api/v1/tables?limit=100&after=cursor_string
- When "after" is null/missing, you've reached the end
"""

from typing import Optional, List, Dict, Any, Iterator, Generator
from dataclasses import dataclass, field
from enum import Enum

from .config import AgentConfig, PaginationConfig
from .http_client import ProxyAwareClient, NotFoundError
from .logging_module import EnrichmentLogger, get_logger


class AssetType(Enum):
    """
    Supported OpenMetadata entity types for discovery.
    
    Each value corresponds to the API endpoint path segment.
    """
    TABLES = "tables"
    DASHBOARDS = "dashboards"
    PIPELINES = "pipelines"
    TOPICS = "topics"
    ML_MODELS = "mlmodels"
    CONTAINERS = "containers"
    
    @classmethod
    def from_string(cls, value: str) -> 'AssetType':
        """Parse string to AssetType, handling common variations."""
        mapping = {
            'tables': cls.TABLES,
            'table': cls.TABLES,
            'dashboards': cls.DASHBOARDS,
            'dashboard': cls.DASHBOARDS,
            'pipelines': cls.PIPELINES,
            'pipeline': cls.PIPELINES,
            'topics': cls.TOPICS,
            'topic': cls.TOPICS,
            'mlmodels': cls.ML_MODELS,
            'mlmodel': cls.ML_MODELS,
            'ml_models': cls.ML_MODELS,
            'containers': cls.CONTAINERS,
            'container': cls.CONTAINERS,
        }
        normalized = value.lower().strip()
        if normalized not in mapping:
            raise ValueError(f"Unknown asset type: {value}. Valid types: {list(mapping.keys())}")
        return mapping[normalized]


@dataclass
class EntityReference:
    """
    Reference to another OM entity.
    
    EntityReference is OM's way of linking entities together.
    For example, a table's owner is an EntityReference to a User or Team.
    
    Key fields:
    - id: UUID of the referenced entity
    - type: Entity type (user, team, tag, glossaryTerm, etc.)
    - name: Display name
    - fullyQualifiedName: FQN for lookup
    """
    id: str
    type: str
    name: str
    fullyQualifiedName: Optional[str] = None
    description: Optional[str] = None
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'EntityReference':
        return cls(
            id=data.get('id', ''),
            type=data.get('type', ''),
            name=data.get('name', ''),
            fullyQualifiedName=data.get('fullyQualifiedName'),
            description=data.get('description')
        )
    
    def to_dict(self) -> Dict[str, Any]:
        result = {
            'id': self.id,
            'type': self.type,
            'name': self.name
        }
        if self.fullyQualifiedName:
            result['fullyQualifiedName'] = self.fullyQualifiedName
        return result


@dataclass
class TagLabel:
    """
    Tag applied to an entity.
    
    OM Tags are organized hierarchically:
    - Classification: Top-level category (e.g., "PII", "Tier")
    - Tag: Specific tag within classification (e.g., "Sensitive", "Tier1")
    
    The tagFQN is "{classification}.{tag}" like "PII.Sensitive"
    """
    tagFQN: str
    labelType: str = "Manual"  # Manual, Propagated, Automated, Derived
    state: str = "Confirmed"   # Suggested, Confirmed
    source: str = "Classification"  # Classification, Glossary
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'TagLabel':
        return cls(
            tagFQN=data.get('tagFQN', ''),
            labelType=data.get('labelType', 'Manual'),
            state=data.get('state', 'Confirmed'),
            source=data.get('source', 'Classification')
        )
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            'tagFQN': self.tagFQN,
            'labelType': self.labelType,
            'state': self.state,
            'source': self.source
        }


@dataclass
class DiscoveredAsset:
    """
    A metadata asset discovered from OpenMetadata.
    
    This is a normalized representation that works across all asset types.
    It contains the core fields needed for enrichment operations.
    """
    # Core identification
    id: str                          # UUID
    name: str                        # Display name  
    fullyQualifiedName: str          # FQN - unique identifier
    asset_type: AssetType            # Type of asset
    
    # Current metadata (may be enriched)
    description: Optional[str] = None
    owner: Optional[EntityReference] = None
    tags: List[TagLabel] = field(default_factory=list)
    
    # Hierarchy/context
    service: Optional[str] = None           # Service name (database, dashboard service, etc.)
    database: Optional[str] = None          # For tables: database name
    schema_name: Optional[str] = None       # For tables: schema name
    
    # Additional metadata
    columns: Optional[List[Dict]] = None    # For tables: column metadata
    href: Optional[str] = None              # API link to this entity
    version: Optional[float] = None         # Entity version (for optimistic locking)
    
    # Extension/custom properties
    extension: Optional[Dict[str, Any]] = None
    
    # Glossary terms
    glossary_terms: List[EntityReference] = field(default_factory=list)
    
    # Raw data for fields we don't explicitly model
    _raw: Dict[str, Any] = field(default_factory=dict, repr=False)
    
    @classmethod
    def from_api_response(cls, data: Dict[str, Any], asset_type: AssetType) -> 'DiscoveredAsset':
        """
        Parse API response into DiscoveredAsset.
        
        Handles the variations in response structure across different entity types.
        """
        # Parse owner if present
        owner = None
        if 'owner' in data and data['owner']:
            owner = EntityReference.from_dict(data['owner'])
        
        # Parse tags
        tags = []
        for tag_data in data.get('tags', []):
            tags.append(TagLabel.from_dict(tag_data))
        
        # Parse glossary terms (stored differently than tags)
        glossary_terms = []
        for term_data in data.get('glossaryTerms', []) or []:
            glossary_terms.append(EntityReference.from_dict(term_data))
        
        # Extract service info (structure varies by entity type)
        service = None
        if 'service' in data and data['service']:
            service = data['service'].get('name') or data['service'].get('fullyQualifiedName')
        
        return cls(
            id=data.get('id', ''),
            name=data.get('name', ''),
            fullyQualifiedName=data.get('fullyQualifiedName', ''),
            asset_type=asset_type,
            description=data.get('description'),
            owner=owner,
            tags=tags,
            service=service,
            database=data.get('database', {}).get('name') if 'database' in data else None,
            schema_name=data.get('databaseSchema', {}).get('name') if 'databaseSchema' in data else None,
            columns=data.get('columns'),
            href=data.get('href'),
            version=data.get('version'),
            extension=data.get('extension'),
            glossary_terms=glossary_terms,
            _raw=data
        )
    
    def has_description(self) -> bool:
        """Check if asset has a non-empty description."""
        return bool(self.description and self.description.strip())
    
    def has_owner(self) -> bool:
        """Check if asset has an assigned owner."""
        return self.owner is not None
    
    def has_tags(self) -> bool:
        """Check if asset has any tags."""
        return len(self.tags) > 0
    
    def has_tag(self, tag_fqn: str) -> bool:
        """Check if asset has a specific tag by FQN."""
        return any(t.tagFQN.lower() == tag_fqn.lower() for t in self.tags)
    
    def get_api_path(self) -> str:
        """
        Get the API path for this specific asset.
        
        Uses FQN in URL path for operations:
        /api/v1/{entity_type}/name/{url_encoded_fqn}
        """
        from urllib.parse import quote
        encoded_fqn = quote(self.fullyQualifiedName, safe='')
        return f"/api/v1/{self.asset_type.value}/name/{encoded_fqn}"


class AssetDiscovery:
    """
    Service for discovering metadata assets in OpenMetadata.
    
    Usage:
        discovery = AssetDiscovery(client, config, logger)
        
        # Iterate over all tables with pagination handled automatically
        for asset in discovery.discover_assets(AssetType.TABLES):
            print(f"Found: {asset.fullyQualifiedName}")
        
        # Or get a specific asset by FQN
        asset = discovery.get_asset_by_fqn(AssetType.TABLES, "prod.analytics.users")
    """
    
    def __init__(
        self,
        client: ProxyAwareClient,
        config: AgentConfig,
        logger: Optional[EnrichmentLogger] = None
    ):
        self._client = client
        self._config = config
        self._logger = logger or get_logger()
        self._pagination_config = config.pagination
    
    def discover_assets(
        self,
        asset_type: AssetType,
        limit: Optional[int] = None,
        fields: Optional[List[str]] = None,
        filter_query: Optional[str] = None
    ) -> Generator[DiscoveredAsset, None, None]:
        """
        Discover assets of a given type with automatic pagination.
        
        This is a generator that yields assets one at a time, handling
        pagination transparently. Memory efficient for large catalogs.
        
        Args:
            asset_type: Type of asset to discover
            limit: Max assets to fetch per page (default from config)
            fields: Additional fields to include in response
            filter_query: Optional ES query to filter results
            
        Yields:
            DiscoveredAsset objects
            
        Example:
            # Get all tables with owners and tags
            for table in discovery.discover_assets(
                AssetType.TABLES,
                fields=["owners", "tags", "columns"]
            ):
                process(table)
        """
        page_limit = limit or self._pagination_config.limit
        total_fetched = 0
        after_cursor = None
        page_number = 0
        
        # Fields to include - these control what data OM returns
        # More fields = more data but slower response
        include_fields = fields or ["owners", "tags"]
        
        while True:
            page_number += 1
            
            # Build query parameters
            params: Dict[str, Any] = {
                "limit": page_limit,
                "fields": ",".join(include_fields)
            }
            
            # Add cursor for pagination (after first page)
            if after_cursor:
                params["after"] = after_cursor
            
            # Add optional filter
            if filter_query:
                params["q"] = filter_query
            
            # Make API call
            api_path = f"/api/v1/{asset_type.value}"
            response = self._client.get(api_path, params=params)
            
            if not response.data:
                break
            
            # Parse response
            assets_data = response.data.get('data', [])
            paging = response.data.get('paging', {})
            
            # Log discovery progress
            total_count = paging.get('total')
            self._logger.log_discovery(
                asset_type=asset_type.value,
                count=len(assets_data),
                page=page_number,
                total=total_count
            )
            
            # Yield each asset
            for asset_data in assets_data:
                asset = DiscoveredAsset.from_api_response(asset_data, asset_type)
                yield asset
                total_fetched += 1
                
                # Check max records limit
                if self._pagination_config.max_records:
                    if total_fetched >= self._pagination_config.max_records:
                        return
            
            # Check for next page
            after_cursor = paging.get('after')
            if not after_cursor:
                # No more pages
                break
    
    def get_asset_by_fqn(
        self,
        asset_type: AssetType,
        fqn: str,
        fields: Optional[List[str]] = None
    ) -> Optional[DiscoveredAsset]:
        """
        Fetch a specific asset by its Fully Qualified Name.
        
        Args:
            asset_type: Type of asset
            fqn: Fully Qualified Name (e.g., "prod.analytics.users")
            fields: Additional fields to include
            
        Returns:
            DiscoveredAsset or None if not found
            
        Example:
            table = discovery.get_asset_by_fqn(
                AssetType.TABLES,
                "snowflake.analytics.public.user_events"
            )
        """
        from urllib.parse import quote
        
        # URL-encode the FQN (it may contain dots and special chars)
        encoded_fqn = quote(fqn, safe='')
        
        include_fields = fields or ["owners", "tags"]
        
        params = {"fields": ",".join(include_fields)}
        api_path = f"/api/v1/{asset_type.value}/name/{encoded_fqn}"
        
        try:
            response = self._client.get(api_path, params=params)
            if response.data:
                return DiscoveredAsset.from_api_response(response.data, asset_type)
        except NotFoundError:
            return None
        
        return None
    
    def get_asset_by_id(
        self,
        asset_type: AssetType,
        entity_id: str,
        fields: Optional[List[str]] = None
    ) -> Optional[DiscoveredAsset]:
        """
        Fetch a specific asset by its UUID.
        
        Args:
            asset_type: Type of asset
            entity_id: UUID of the entity
            fields: Additional fields to include
            
        Returns:
            DiscoveredAsset or None if not found
        """
        include_fields = fields or ["owners", "tags"]
        
        params = {"fields": ",".join(include_fields)}
        api_path = f"/api/v1/{asset_type.value}/{entity_id}"
        
        try:
            response = self._client.get(api_path, params=params)
            if response.data:
                return DiscoveredAsset.from_api_response(response.data, asset_type)
        except NotFoundError:
            return None
        
        return None
    
    def count_assets(self, asset_type: AssetType) -> int:
        """
        Get total count of assets of a given type.
        
        Makes a minimal request to just get the count.
        """
        params = {"limit": 1}  # Minimal data
        api_path = f"/api/v1/{asset_type.value}"
        
        response = self._client.get(api_path, params=params)
        
        if response.data:
            return response.data.get('paging', {}).get('total', 0)
        return 0
    
    def search_assets(
        self,
        query: str,
        asset_types: Optional[List[AssetType]] = None,
        limit: int = 50
    ) -> List[DiscoveredAsset]:
        """
        Search for assets using OM's search endpoint.
        
        Uses Elasticsearch query syntax for flexible searches.
        
        Args:
            query: Search query string
            asset_types: Filter to specific types (default: all)
            limit: Max results to return
            
        Returns:
            List of matching assets
            
        Example:
            # Find all tables with "user" in name
            results = discovery.search_assets("user*", [AssetType.TABLES])
        """
        params: Dict[str, Any] = {
            "q": query,
            "from": 0,
            "size": limit,
            "index": "all"  # Search all indices
        }
        
        # Filter by asset type if specified
        if asset_types:
            # OM uses lowercase entity types in search index
            type_filter = ",".join(at.value for at in asset_types)
            params["index"] = type_filter
        
        response = self._client.get("/api/v1/search/query", params=params)
        
        assets = []
        if response.data and 'hits' in response.data:
            hits = response.data['hits'].get('hits', [])
            for hit in hits:
                source = hit.get('_source', {})
                # Determine asset type from index name
                index = hit.get('_index', '')
                try:
                    # Index name includes type like "table_search_index"
                    type_str = index.split('_')[0]
                    if type_str.endswith('s'):
                        type_str = type_str  # Already plural
                    else:
                        type_str = type_str + 's'  # Make plural
                    asset_type = AssetType.from_string(type_str)
                    assets.append(DiscoveredAsset.from_api_response(source, asset_type))
                except (ValueError, IndexError):
                    continue  # Skip unknown types
        
        return assets
    
    def discover_multiple_types(
        self,
        asset_types: List[AssetType]
    ) -> Generator[DiscoveredAsset, None, None]:
        """
        Discover assets across multiple types.
        
        Convenience method to iterate over several asset types in one loop.
        
        Args:
            asset_types: List of asset types to discover
            
        Yields:
            DiscoveredAsset objects from all specified types
        """
        for asset_type in asset_types:
            self._logger.log_enrichment(
                event="discovery_started",
                asset_type=asset_type.value,
                operation="discover"
            )
            yield from self.discover_assets(asset_type)


def create_discovery(
    client: ProxyAwareClient,
    config: AgentConfig,
    logger: Optional[EnrichmentLogger] = None
) -> AssetDiscovery:
    """Factory function to create an AssetDiscovery instance."""
    return AssetDiscovery(client, config, logger)
