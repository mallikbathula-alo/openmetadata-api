"""
OpenMetadata Enrichment Agent - Main Orchestrator
==================================================

This module provides the main EnrichmentAgent class that orchestrates
the entire enrichment workflow:

1. Load configuration from environment
2. Initialize HTTP client, logger, discovery, and enrichment services
3. Connect to OpenMetadata via SDM proxy
4. Discover assets based on configuration
5. Apply enrichment rules to each asset
6. Log all actions and produce summary report

The agent is designed to be:
- Idempotent: Safe to run multiple times (skips already-enriched assets)
- Resumable: Can be stopped and restarted
- Observable: Full audit log of all operations
- Configurable: Behavior controlled via environment variables

Usage:
    # Simple usage
    from om_enrichment_agent import EnrichmentAgent, AgentConfig
    
    config = AgentConfig.load_from_env()
    with EnrichmentAgent(config) as agent:
        summary = agent.run()
        print(f"Processed {summary.assets_processed} assets")
    
    # Or use the module entry point
    python -m om_enrichment_agent
"""

import time
import sys
from typing import Optional, List, Dict, Any, Callable
from dataclasses import dataclass, field
from contextlib import contextmanager

from .config import AgentConfig, EnrichmentConfig
from .logging_module import EnrichmentLogger, initialize_logger, get_logger
from .http_client import ProxyAwareClient, create_client, OMAPIError
from .discovery import AssetDiscovery, AssetType, DiscoveredAsset, create_discovery
from .enrichment import MetadataEnricher, EnrichmentResult, create_enricher


@dataclass
class EnrichmentSummary:
    """
    Summary of an enrichment run.
    
    Contains statistics and details about what was processed/changed.
    """
    # Timing
    start_time: str
    end_time: str
    duration_seconds: float
    
    # Asset counts
    assets_discovered: int = 0
    assets_processed: int = 0
    assets_skipped: int = 0
    
    # Enrichment counts
    descriptions_added: int = 0
    tags_added: int = 0
    owners_set: int = 0
    custom_properties_set: int = 0
    glossary_terms_added: int = 0
    
    # Error tracking
    errors: int = 0
    error_details: List[Dict[str, Any]] = field(default_factory=list)
    
    # Config summary (for auditing)
    config_summary: Dict[str, Any] = field(default_factory=dict)
    
    @property
    def success_rate(self) -> float:
        """Calculate success rate as percentage."""
        if self.assets_processed == 0:
            return 100.0
        return ((self.assets_processed - self.errors) / self.assets_processed) * 100
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "timing": {
                "start_time": self.start_time,
                "end_time": self.end_time,
                "duration_seconds": self.duration_seconds
            },
            "assets": {
                "discovered": self.assets_discovered,
                "processed": self.assets_processed,
                "skipped": self.assets_skipped
            },
            "enrichments": {
                "descriptions_added": self.descriptions_added,
                "tags_added": self.tags_added,
                "owners_set": self.owners_set,
                "custom_properties_set": self.custom_properties_set,
                "glossary_terms_added": self.glossary_terms_added
            },
            "errors": {
                "count": self.errors,
                "details": self.error_details[:10]  # Limit to first 10
            },
            "success_rate_percent": round(self.success_rate, 2),
            "config": self.config_summary
        }


class EnrichmentAgent:
    """
    Main orchestrator for OpenMetadata enrichment operations.
    
    The agent coordinates:
    - Configuration loading and validation
    - HTTP client setup with SDM proxy routing
    - Asset discovery with pagination
    - Enrichment rule application
    - Audit logging and reporting
    
    Design Patterns:
    - Strategy: Enrichment rules are pluggable
    - Template Method: run() defines workflow, hooks are overridable
    - Context Manager: Properly manages HTTP client lifecycle
    
    Example:
        config = AgentConfig.load_from_env()
        
        with EnrichmentAgent(config) as agent:
            # Test connection first
            if agent.test_connection():
                # Run enrichment
                summary = agent.run()
                print(f"Success rate: {summary.success_rate}%")
    """
    
    def __init__(self, config: AgentConfig):
        """
        Initialize the enrichment agent.
        
        Args:
            config: Fully loaded AgentConfig
        """
        self._config = config
        self._logger: Optional[EnrichmentLogger] = None
        self._client: Optional[ProxyAwareClient] = None
        self._discovery: Optional[AssetDiscovery] = None
        self._enricher: Optional[MetadataEnricher] = None
        self._initialized = False
        
        # Custom enrichment rules (can be added via add_enrichment_rule)
        self._custom_rules: List[Callable[[DiscoveredAsset, MetadataEnricher], List[EnrichmentResult]]] = []
    
    def initialize(self):
        """
        Initialize all agent components.
        
        This is called automatically by __enter__, but can be called
        manually if not using context manager.
        """
        if self._initialized:
            return
        
        # Initialize logger first
        self._logger = initialize_logger(self._config.logging)
        
        # Validate config and log warnings
        warnings = self._config.validate()
        for warning in warnings:
            self._logger.log_enrichment(
                event="config_warning",
                operation="initialization",
                status="warning",
                details={"message": warning}
            )
        
        # Create HTTP client
        self._client = create_client(self._config, self._logger)
        
        # Create discovery and enrichment services
        self._discovery = create_discovery(self._client, self._config, self._logger)
        self._enricher = create_enricher(self._client, self._config, self._logger)
        
        self._initialized = True
        
        self._logger.log_enrichment(
            event="agent_initialized",
            operation="initialization",
            details={
                "asset_types": self._config.enrichment.asset_types,
                "dry_run": self._config.enrichment.dry_run
            }
        )
    
    def close(self):
        """Clean up resources."""
        if self._client:
            self._client.close()
            self._client = None
        self._initialized = False
    
    def __enter__(self):
        """Context manager entry - initialize components."""
        self.initialize()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - clean up resources."""
        self.close()
        return False
    
    def test_connection(self) -> bool:
        """
        Test connectivity to OpenMetadata via the SDM proxy.
        
        Makes a simple API call to verify:
        - SDM proxy is reachable
        - Proxy authentication works
        - OM authentication works
        - OM API is responding
        
        Returns:
            True if connection successful, False otherwise
        """
        if not self._initialized:
            self.initialize()
        
        try:
            # Try to get server version/info
            response = self._client.get("/api/v1/system/version")
            
            if response.is_success:
                version_info = response.data or {}
                self._logger.log_enrichment(
                    event="connection_test_success",
                    operation="test_connection",
                    details={
                        "om_version": version_info.get('version'),
                        "revision": version_info.get('revision')
                    }
                )
                return True
            else:
                self._logger.log_enrichment(
                    event="connection_test_failed",
                    operation="test_connection",
                    status="failure",
                    details={"status_code": response.status_code}
                )
                return False
                
        except OMAPIError as e:
            self._logger.log_error(
                event="connection_test_error",
                error=e,
                operation="test_connection"
            )
            return False
    
    def add_enrichment_rule(
        self,
        rule: Callable[[DiscoveredAsset, MetadataEnricher], List[EnrichmentResult]]
    ):
        """
        Add a custom enrichment rule.
        
        Rules are functions that receive an asset and enricher, and return
        a list of enrichment results. This allows extending enrichment logic
        without modifying the agent.
        
        Args:
            rule: Function(asset, enricher) -> List[EnrichmentResult]
            
        Example:
            def classify_pii(asset, enricher):
                if "email" in asset.name.lower():
                    return [enricher.add_tag(asset, "PII.Email")]
                return []
            
            agent.add_enrichment_rule(classify_pii)
        """
        self._custom_rules.append(rule)
    
    def run(
        self,
        asset_types: Optional[List[str]] = None,
        max_assets: Optional[int] = None
    ) -> EnrichmentSummary:
        """
        Run the enrichment workflow.
        
        This is the main entry point that orchestrates:
        1. Discovery of assets
        2. Application of enrichment rules
        3. Logging and error handling
        4. Summary generation
        
        Args:
            asset_types: Override configured asset types (optional)
            max_assets: Limit total assets to process (optional)
            
        Returns:
            EnrichmentSummary with statistics and details
        """
        if not self._initialized:
            self.initialize()
        
        from datetime import datetime, timezone
        
        start_time = datetime.now(timezone.utc)
        start_time_str = start_time.isoformat()
        start_perf = time.perf_counter()
        
        # Initialize summary
        summary = EnrichmentSummary(
            start_time=start_time_str,
            end_time="",
            duration_seconds=0,
            config_summary={
                "asset_types": asset_types or self._config.enrichment.asset_types,
                "dry_run": self._config.enrichment.dry_run,
                "default_owner": self._config.enrichment.default_owner_fqn,
                "default_tags": self._config.enrichment.default_tags
            }
        )
        
        # Log run start
        self._logger.log_run_start(summary.config_summary)
        
        # Determine asset types to process
        types_to_process = asset_types or self._config.enrichment.asset_types
        asset_type_enums = [AssetType.from_string(t) for t in types_to_process]
        
        # Process assets
        assets_seen = 0
        for asset in self._discovery.discover_multiple_types(asset_type_enums):
            summary.assets_discovered += 1
            
            # Check max_assets limit
            if max_assets and assets_seen >= max_assets:
                break
            
            try:
                results = self._enrich_asset(asset)
                summary.assets_processed += 1
                
                # Aggregate results
                for result in results:
                    if result.skipped:
                        continue
                    if not result.success:
                        summary.errors += 1
                        summary.error_details.append({
                            "asset_fqn": result.asset_fqn,
                            "operation": result.operation,
                            "error": result.error
                        })
                    else:
                        # Count successful enrichments by type
                        if result.operation == "add_description":
                            summary.descriptions_added += 1
                        elif result.operation in ("add_tag", "add_tags"):
                            summary.tags_added += 1
                        elif result.operation == "set_owner":
                            summary.owners_set += 1
                        elif result.operation.startswith("set_custom"):
                            summary.custom_properties_set += 1
                        elif result.operation == "add_glossary_term":
                            summary.glossary_terms_added += 1
                
                assets_seen += 1
                
            except Exception as e:
                summary.errors += 1
                summary.error_details.append({
                    "asset_fqn": asset.fullyQualifiedName,
                    "operation": "enrich_asset",
                    "error": str(e)
                })
                self._logger.log_error(
                    event="enrichment_error",
                    error=e,
                    asset_fqn=asset.fullyQualifiedName,
                    asset_type=asset.asset_type.value
                )
        
        # Calculate timing
        end_time = datetime.now(timezone.utc)
        duration = time.perf_counter() - start_perf
        
        summary.end_time = end_time.isoformat()
        summary.duration_seconds = round(duration, 2)
        
        # Log completion
        self._logger.log_run_complete(
            assets_processed=summary.assets_processed,
            enrichments_applied=(
                summary.descriptions_added +
                summary.tags_added +
                summary.owners_set +
                summary.custom_properties_set +
                summary.glossary_terms_added
            ),
            errors=summary.errors,
            duration_seconds=summary.duration_seconds
        )
        
        return summary
    
    def _enrich_asset(self, asset: DiscoveredAsset) -> List[EnrichmentResult]:
        """
        Apply all enrichment operations to a single asset.
        
        This method applies:
        1. Default enrichments from config
        2. Glossary mappings from config
        3. Custom rules added via add_enrichment_rule()
        
        Returns:
            List of all enrichment results
        """
        results = []
        
        # Apply default enrichments
        default_results = self._enricher.apply_default_enrichments(asset)
        results.extend(default_results)
        
        # Apply glossary mappings
        glossary_results = self._enricher.apply_glossary_mappings(asset)
        results.extend(glossary_results)
        
        # Apply custom rules
        for rule in self._custom_rules:
            try:
                rule_results = rule(asset, self._enricher)
                results.extend(rule_results)
            except Exception as e:
                self._logger.log_error(
                    event="custom_rule_error",
                    error=e,
                    asset_fqn=asset.fullyQualifiedName,
                    details={"rule": rule.__name__ if hasattr(rule, '__name__') else str(rule)}
                )
        
        return results
    
    def enrich_single_asset(
        self,
        asset_type: str,
        asset_fqn: str,
        operations: Optional[Dict[str, Any]] = None
    ) -> List[EnrichmentResult]:
        """
        Enrich a single specific asset.
        
        Useful for testing or targeted enrichment.
        
        Args:
            asset_type: Type of asset (table, dashboard, etc.)
            asset_fqn: Fully Qualified Name of the asset
            operations: Dict of operations to perform:
                {
                    "description": "New description",
                    "tags": ["Tag.Name"],
                    "owner": {"fqn": "team_name", "type": "team"},
                    "custom_properties": {"prop": "value"},
                    "glossary_terms": ["Glossary.Term"]
                }
        
        Returns:
            List of enrichment results
        """
        if not self._initialized:
            self.initialize()
        
        # Fetch the asset
        type_enum = AssetType.from_string(asset_type)
        asset = self._discovery.get_asset_by_fqn(type_enum, asset_fqn)
        
        if not asset:
            return [EnrichmentResult(
                asset_fqn=asset_fqn,
                asset_type=type_enum,
                operation="fetch_asset",
                success=False,
                error=f"Asset not found: {asset_type}/{asset_fqn}"
            )]
        
        results = []
        operations = operations or {}
        
        # Apply specified operations
        if "description" in operations:
            result = self._enricher.add_description(
                asset,
                operations["description"],
                overwrite=operations.get("overwrite_description", False)
            )
            results.append(result)
        
        if "tags" in operations:
            tag_results = self._enricher.add_tags(asset, operations["tags"])
            results.extend(tag_results)
        
        if "owner" in operations:
            owner_info = operations["owner"]
            result = self._enricher.set_owner(
                asset,
                owner_info.get("fqn", ""),
                owner_type=owner_info.get("type", "team"),
                overwrite=operations.get("overwrite_owner", False)
            )
            results.append(result)
        
        if "custom_properties" in operations:
            prop_results = self._enricher.set_custom_properties(
                asset,
                operations["custom_properties"]
            )
            results.extend(prop_results)
        
        if "glossary_terms" in operations:
            for term_fqn in operations["glossary_terms"]:
                result = self._enricher.add_glossary_term(asset, term_fqn)
                results.append(result)
        
        return results


def create_agent(config: AgentConfig) -> EnrichmentAgent:
    """Factory function to create an EnrichmentAgent."""
    return EnrichmentAgent(config)
