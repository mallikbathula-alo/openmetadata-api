"""
OpenMetadata Enrichment Agent - Metadata Enrichment Module
===========================================================

This module handles enriching metadata assets with descriptions, tags,
owners, custom properties, and glossary terms.

Enrichment Operations Use JSON Patch:
------------------------------------
OpenMetadata's PATCH endpoint uses JSON Patch (RFC 6902) for partial updates.
This allows modifying specific fields without affecting others.

JSON Patch operations:
- "add": Add a new value (or replace if path exists)
- "remove": Remove a value at path
- "replace": Replace value at path (must exist)
- "move": Move value from one path to another
- "copy": Copy value to another path
- "test": Assert value equals expected (for conditional updates)

Example Patch Requests:
----------------------
# Add description
[{"op": "add", "path": "/description", "value": "My description"}]

# Add a tag
[{"op": "add", "path": "/tags/0", "value": {"tagFQN": "PII.Sensitive", ...}}]

# Set owner (replace entire owner object)
[{"op": "add", "path": "/owner", "value": {"id": "...", "type": "user"}}]

# Add custom property
[{"op": "add", "path": "/extension/myProperty", "value": "myValue"}]

Path Format:
-----------
JSON Pointer (RFC 6901) format:
- /description - root level description field
- /tags/0 - first element of tags array
- /extension/customField - nested field in extension object
"""

import json
from typing import Optional, List, Dict, Any, Union
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from urllib.parse import quote

from .config import AgentConfig, EnrichmentConfig
from .http_client import ProxyAwareClient, NotFoundError, OMAPIError
from .discovery import DiscoveredAsset, AssetType, EntityReference, TagLabel
from .logging_module import EnrichmentLogger, get_logger
from .asset_provisioner import AssetProvisioner, ProvisionResult


class PatchOperation(Enum):
    """JSON Patch operation types."""
    ADD = "add"
    REMOVE = "remove"
    REPLACE = "replace"
    MOVE = "move"
    COPY = "copy"
    TEST = "test"


@dataclass
class PatchOp:
    """
    A single JSON Patch operation.
    
    Represents one change to be applied to an entity.
    Multiple PatchOp objects are batched into a single PATCH request.
    """
    op: PatchOperation
    path: str
    value: Optional[Any] = None
    from_path: Optional[str] = None  # For move/copy operations
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to JSON Patch format."""
        result = {"op": self.op.value, "path": self.path}
        if self.value is not None:
            result["value"] = self.value
        if self.from_path:
            result["from"] = self.from_path
        return result


@dataclass
class EnrichmentResult:
    """
    Result of an enrichment operation.
    
    Contains information about what was changed and whether it succeeded.
    """
    asset_fqn: str
    asset_type: AssetType
    operation: str
    success: bool
    field_changed: Optional[str] = None
    old_value: Optional[Any] = None
    new_value: Optional[Any] = None
    error: Optional[str] = None
    skipped: bool = False
    skip_reason: Optional[str] = None


class MetadataEnricher:
    """
    Service for enriching metadata assets in OpenMetadata.
    
    Provides methods to add/update:
    - Descriptions
    - Tags / classification labels
    - Owners (users or teams)
    - Custom properties (extension fields)
    - Glossary term linkages
    
    Usage:
        enricher = MetadataEnricher(client, config, logger)
        
        # Add description to a table
        result = enricher.add_description(
            asset,
            "This table contains user clickstream events"
        )
        
        # Add multiple tags
        results = enricher.add_tags(
            asset,
            ["PII.Sensitive", "Tier.Tier1"]
        )
        
        # Set owner
        result = enricher.set_owner(asset, "data_engineering", "team")
    """
    
    def __init__(
        self,
        client: ProxyAwareClient,
        config: AgentConfig,
        logger: Optional[EnrichmentLogger] = None,
        auto_provision: bool = True
    ):
        self._client = client
        self._config = config
        self._enrichment_config = config.enrichment
        self._logger = logger or get_logger()
        self._auto_provision = auto_provision
        
        # Initialize asset provisioner for auto-creating tags and glossary terms
        self._provisioner = AssetProvisioner(client, self._logger._logger if hasattr(self._logger, '_logger') else None)
        
        # Load external mappings if configured
        self._glossary_mappings = self._load_glossary_mappings()
        self._custom_properties = self._load_custom_properties()
    
    def _load_glossary_mappings(self) -> Dict[str, str]:
        """
        Load glossary term mappings from JSON file.
        
        Mappings allow automatic glossary term assignment based on patterns.
        Format: {"pattern": "glossaryTermFQN", ...}
        """
        if not self._enrichment_config.glossary_mappings_file:
            return {}
        
        path = Path(self._enrichment_config.glossary_mappings_file)
        if not path.exists():
            return {}
        
        try:
            with open(path) as f:
                return json.load(f)
        except Exception as e:
            self._logger.log_error(
                event="config_load_error",
                error=e,
                details={"file": str(path)}
            )
            return {}
    
    def _load_custom_properties(self) -> Dict[str, Any]:
        """
        Load custom property definitions from JSON file.
        
        Format: {"propertyName": "defaultValue", ...}
        """
        if not self._enrichment_config.custom_properties_file:
            return {}
        
        path = Path(self._enrichment_config.custom_properties_file)
        if not path.exists():
            return {}
        
        try:
            with open(path) as f:
                return json.load(f)
        except Exception as e:
            self._logger.log_error(
                event="config_load_error",
                error=e,
                details={"file": str(path)}
            )
            return {}
    
    def _build_asset_path(self, asset: DiscoveredAsset) -> str:
        """
        Build the API path for patching an asset.
        
        Uses FQN in URL: /api/v1/{type}/name/{encoded_fqn}
        """
        encoded_fqn = quote(asset.fullyQualifiedName, safe='')
        return f"/api/v1/{asset.asset_type.value}/name/{encoded_fqn}"
    
    def _execute_patch(
        self,
        asset: DiscoveredAsset,
        operations: List[PatchOp],
        operation_name: str
    ) -> EnrichmentResult:
        """
        Execute a JSON Patch request against an asset.
        
        Args:
            asset: The asset to update
            operations: List of patch operations to apply
            operation_name: Human-readable name for logging
            
        Returns:
            EnrichmentResult with success/failure info
        """
        # Check dry run mode
        if self._enrichment_config.dry_run:
            self._logger.log_enrichment(
                event=f"{operation_name}_dry_run",
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type.value,
                operation=operation_name,
                status="skipped",
                details={"reason": "dry_run_mode", "would_apply": [op.to_dict() for op in operations]}
            )
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation=operation_name,
                success=True,
                skipped=True,
                skip_reason="dry_run_mode"
            )
        
        # Build and send patch request
        path = self._build_asset_path(asset)
        patch_body = [op.to_dict() for op in operations]
        
        with self._logger.operation_context(
            operation_name,
            asset_fqn=asset.fullyQualifiedName,
            asset_type=asset.asset_type.value
        ) as ctx:
            try:
                response = self._client.patch(path, json_data=patch_body)
                
                if response.is_success:
                    ctx.set_new_value(patch_body)
                    return EnrichmentResult(
                        asset_fqn=asset.fullyQualifiedName,
                        asset_type=asset.asset_type,
                        operation=operation_name,
                        success=True,
                        new_value=patch_body
                    )
                else:
                    error_msg = response.raw_text
                    ctx.set_error(Exception(error_msg))
                    return EnrichmentResult(
                        asset_fqn=asset.fullyQualifiedName,
                        asset_type=asset.asset_type,
                        operation=operation_name,
                        success=False,
                        error=error_msg
                    )
            
            except OMAPIError as e:
                ctx.set_error(e)
                return EnrichmentResult(
                    asset_fqn=asset.fullyQualifiedName,
                    asset_type=asset.asset_type,
                    operation=operation_name,
                    success=False,
                    error=str(e)
                )
    
    # =========================================================================
    # Description Enrichment
    # =========================================================================
    
    def add_description(
        self,
        asset: DiscoveredAsset,
        description: str,
        overwrite: bool = False
    ) -> EnrichmentResult:
        """
        Add or update the description of an asset.
        
        The description field is a markdown-enabled text field shown in OM UI.
        
        Args:
            asset: The asset to update
            description: New description text (markdown supported)
            overwrite: If True, replace existing description. If False, skip if exists.
            
        Returns:
            EnrichmentResult
            
        Example:
            enricher.add_description(
                table,
                "## User Events\\n\\nContains clickstream data from web app.",
                overwrite=False
            )
        """
        # Check if description already exists and we shouldn't overwrite
        if asset.has_description() and not overwrite:
            self._logger.log_enrichment(
                event="description_skipped",
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type.value,
                operation="add_description",
                status="skipped",
                details={"reason": "description_exists"}
            )
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_description",
                success=True,
                skipped=True,
                skip_reason="description_exists"
            )
        
        operations = [
            PatchOp(
                op=PatchOperation.ADD,
                path="/description",
                value=description
            )
        ]
        
        return self._execute_patch(asset, operations, "add_description")
    
    # =========================================================================
    # Column Enrichment
    # =========================================================================
    
    def add_column_description(
        self,
        asset: DiscoveredAsset,
        column_name: str,
        description: str,
        overwrite: bool = False
    ) -> EnrichmentResult:
        """
        Add or update description for a specific column.
        
        OpenMetadata stores columns as an array. We find the column by name
        and update its description field via JSON Patch.
        
        Args:
            asset: The table asset containing the column
            column_name: Name of the column to update
            description: New description text
            overwrite: If True, replace existing description
            
        Returns:
            EnrichmentResult
        """
        # Find column index by name
        column_index = None
        existing_description = None
        
        for i, col in enumerate(asset.columns or []):
            col_name = col.get('name', '')
            if col_name.lower() == column_name.lower():
                column_index = i
                existing_description = col.get('description', '')
                break
        
        if column_index is None:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_column_description",
                success=False,
                error=f"Column '{column_name}' not found"
            )
        
        # Skip if description exists and we shouldn't overwrite
        if existing_description and not overwrite:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_column_description",
                field_changed=f"columns.{column_name}.description",
                success=True,
                skipped=True,
                skip_reason="column_description_exists"
            )
        
        operations = [
            PatchOp(
                op=PatchOperation.ADD,
                path=f"/columns/{column_index}/description",
                value=description
            )
        ]
        
        result = self._execute_patch(asset, operations, "add_column_description")
        result.field_changed = f"columns.{column_name}.description"
        result.old_value = existing_description
        result.new_value = description
        return result
    
    def add_column_tag(
        self,
        asset: DiscoveredAsset,
        column_name: str,
        tag_fqn: str,
        label_type: str = "Manual",
        state: str = "Confirmed"
    ) -> EnrichmentResult:
        """
        Add a tag to a specific column.
        
        Args:
            asset: The table asset containing the column
            column_name: Name of the column to tag
            tag_fqn: Fully qualified tag name (e.g., "PII.Email")
            label_type: How the tag was applied
            state: Tag state
            
        Returns:
            EnrichmentResult
        """
        # Find column index by name
        column_index = None
        column_tags = []
        
        for i, col in enumerate(asset.columns or []):
            col_name = col.get('name', '')
            if col_name.lower() == column_name.lower():
                column_index = i
                column_tags = col.get('tags', [])
                break
        
        if column_index is None:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_column_tag",
                success=False,
                error=f"Column '{column_name}' not found"
            )
        
        # Check if tag already exists on column
        existing_tag_fqns = [t.get('tagFQN', '').lower() for t in column_tags]
        if tag_fqn.lower() in existing_tag_fqns:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_column_tag",
                field_changed=f"columns.{column_name}.tags",
                success=True,
                skipped=True,
                skip_reason=f"tag_exists:{tag_fqn}"
            )
        
        tag_value = {
            "tagFQN": tag_fqn,
            "labelType": label_type,
            "state": state,
            "source": "Classification"
        }
        
        operations = [
            PatchOp(
                op=PatchOperation.ADD,
                path=f"/columns/{column_index}/tags/-",
                value=tag_value
            )
        ]
        
        result = self._execute_patch(asset, operations, "add_column_tag")
        result.field_changed = f"columns.{column_name}.tags"
        result.new_value = tag_fqn
        return result
    
    def enrich_columns(
        self,
        asset: DiscoveredAsset,
        column_enrichments: List[Dict[str, Any]],
        overwrite_descriptions: bool = False
    ) -> List[EnrichmentResult]:
        """
        Enrich multiple columns with descriptions and tags.
        
        Args:
            asset: The table asset
            column_enrichments: List of dicts with keys:
                - column_name: Name of column
                - description: Optional description
                - tags: Optional list of tag FQNs
            overwrite_descriptions: Whether to overwrite existing descriptions
            
        Returns:
            List of EnrichmentResult
        """
        results = []
        
        for col_data in column_enrichments:
            col_name = col_data.get('column_name', '')
            description = col_data.get('description')
            tags = col_data.get('suggested_tags', [])
            
            # Add description if provided
            if description:
                result = self.add_column_description(
                    asset, col_name, description, overwrite=overwrite_descriptions
                )
                results.append(result)
            
            # Add tags if provided
            for tag_fqn in tags:
                result = self.add_column_tag(asset, col_name, tag_fqn)
                results.append(result)
        
        return results

    # =========================================================================
    # Tag Enrichment
    # =========================================================================
    
    def add_tag(
        self,
        asset: DiscoveredAsset,
        tag_fqn: str,
        label_type: str = "Manual",
        state: str = "Confirmed"
    ) -> EnrichmentResult:
        """
        Add a single tag to an asset.
        
        OM Tag Structure:
        - Tags are organized in Classifications (categories)
        - Tag FQN format: "Classification.TagName" (e.g., "PII.Sensitive")
        - Must reference existing tags defined in OM
        
        Args:
            asset: The asset to tag
            tag_fqn: Fully qualified tag name (e.g., "PII.Sensitive")
            label_type: How the tag was applied (Manual, Propagated, Automated)
            state: Tag state (Suggested, Confirmed)
            
        Returns:
            EnrichmentResult
        """
        # Check if tag already exists
        if asset.has_tag(tag_fqn):
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_tag",
                success=True,
                skipped=True,
                skip_reason=f"tag_exists:{tag_fqn}"
            )
        
        # Build tag value according to OM schema
        tag_value = {
            "tagFQN": tag_fqn,
            "labelType": label_type,
            "state": state,
            "source": "Classification"
        }
        
        # Add to end of tags array
        # Using "-" means append to array in JSON Patch
        operations = [
            PatchOp(
                op=PatchOperation.ADD,
                path="/tags/-",
                value=tag_value
            )
        ]
        
        return self._execute_patch(asset, operations, "add_tag")
    
    def add_tags(
        self,
        asset: DiscoveredAsset,
        tag_fqns: List[str]
    ) -> List[EnrichmentResult]:
        """
        Add multiple tags to an asset.
        
        Adds each tag in a single batch request for efficiency.
        
        Args:
            asset: The asset to tag
            tag_fqns: List of tag FQNs to add
            
        Returns:
            List of EnrichmentResult (one per tag)
        """
        results = []
        operations = []
        tags_to_add = []
        
        for tag_fqn in tag_fqns:
            # Skip if already exists
            if asset.has_tag(tag_fqn):
                results.append(EnrichmentResult(
                    asset_fqn=asset.fullyQualifiedName,
                    asset_type=asset.asset_type,
                    operation="add_tag",
                    success=True,
                    skipped=True,
                    skip_reason=f"tag_exists:{tag_fqn}"
                ))
                continue
            
            tag_value = {
                "tagFQN": tag_fqn,
                "labelType": "Manual",
                "state": "Confirmed",
                "source": "Classification"
            }
            operations.append(
                PatchOp(op=PatchOperation.ADD, path="/tags/-", value=tag_value)
            )
            tags_to_add.append(tag_fqn)
        
        # Execute all tag additions in one request
        if operations:
            result = self._execute_patch(asset, operations, "add_tags")
            # Create individual results for each tag
            for tag_fqn in tags_to_add:
                results.append(EnrichmentResult(
                    asset_fqn=asset.fullyQualifiedName,
                    asset_type=asset.asset_type,
                    operation="add_tag",
                    success=result.success,
                    new_value=tag_fqn,
                    error=result.error
                ))
        
        return results
    
    def remove_tag(
        self,
        asset: DiscoveredAsset,
        tag_fqn: str
    ) -> EnrichmentResult:
        """
        Remove a tag from an asset.
        
        Args:
            asset: The asset to modify
            tag_fqn: Tag FQN to remove
            
        Returns:
            EnrichmentResult
        """
        # Find tag index
        tag_index = None
        for i, tag in enumerate(asset.tags):
            if tag.tagFQN.lower() == tag_fqn.lower():
                tag_index = i
                break
        
        if tag_index is None:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="remove_tag",
                success=True,
                skipped=True,
                skip_reason="tag_not_found"
            )
        
        operations = [
            PatchOp(
                op=PatchOperation.REMOVE,
                path=f"/tags/{tag_index}"
            )
        ]
        
        return self._execute_patch(asset, operations, "remove_tag")
    
    # =========================================================================
    # Owner Enrichment
    # =========================================================================
    
    def set_owner(
        self,
        asset: DiscoveredAsset,
        owner_fqn: str,
        owner_type: str = "user",
        overwrite: bool = False
    ) -> EnrichmentResult:
        """
        Set the owner of an asset.
        
        OM Owner Types:
        - "user": Individual user account
        - "team": Team/group (recommended for shared ownership)
        
        Owner FQN:
        - For users: just the username (e.g., "admin", "john.doe")
        - For teams: team name (e.g., "data_engineering")
        
        Args:
            asset: The asset to update
            owner_fqn: FQN of the owner (user or team name)
            owner_type: "user" or "team"
            overwrite: If True, replace existing owner
            
        Returns:
            EnrichmentResult
        """
        # Check if owner already exists
        if asset.has_owner() and not overwrite:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="set_owner",
                success=True,
                skipped=True,
                skip_reason="owner_exists",
                old_value=asset.owner.fullyQualifiedName if asset.owner else None
            )
        
        # First, we need to look up the owner entity to get its ID
        owner_ref = self._resolve_owner_reference(owner_fqn, owner_type)
        if not owner_ref:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="set_owner",
                success=False,
                error=f"Owner not found: {owner_type}/{owner_fqn}"
            )
        
        owner_value = {
            "id": owner_ref.id,
            "type": owner_ref.type,
            "name": owner_ref.name
        }
        if owner_ref.fullyQualifiedName:
            owner_value["fullyQualifiedName"] = owner_ref.fullyQualifiedName
        
        operations = [
            PatchOp(
                op=PatchOperation.ADD,
                path="/owner",
                value=owner_value
            )
        ]
        
        result = self._execute_patch(asset, operations, "set_owner")
        result.old_value = asset.owner.fullyQualifiedName if asset.owner else None
        result.new_value = owner_fqn
        return result
    
    def _resolve_owner_reference(
        self,
        owner_fqn: str,
        owner_type: str
    ) -> Optional[EntityReference]:
        """
        Look up a user or team by FQN to get EntityReference.
        
        OM requires the owner's UUID, so we need to fetch the entity first.
        """
        encoded_fqn = quote(owner_fqn, safe='')
        
        # Determine endpoint based on type
        if owner_type == "team":
            path = f"/api/v1/teams/name/{encoded_fqn}"
        else:
            path = f"/api/v1/users/name/{encoded_fqn}"
        
        try:
            response = self._client.get(path)
            if response.data:
                return EntityReference(
                    id=response.data.get('id', ''),
                    type=owner_type,
                    name=response.data.get('name', ''),
                    fullyQualifiedName=response.data.get('fullyQualifiedName')
                )
        except NotFoundError:
            self._logger.log_error(
                event="owner_lookup_failed",
                error=NotFoundError(f"Owner not found: {owner_type}/{owner_fqn}"),
                details={"owner_type": owner_type, "owner_fqn": owner_fqn}
            )
        except OMAPIError as e:
            self._logger.log_error(
                event="owner_lookup_error",
                error=e,
                details={"owner_type": owner_type, "owner_fqn": owner_fqn}
            )
        
        return None
    
    def remove_owner(self, asset: DiscoveredAsset) -> EnrichmentResult:
        """
        Remove the owner from an asset.
        
        Returns:
            EnrichmentResult
        """
        if not asset.has_owner():
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="remove_owner",
                success=True,
                skipped=True,
                skip_reason="no_owner"
            )
        
        operations = [
            PatchOp(
                op=PatchOperation.REMOVE,
                path="/owner"
            )
        ]
        
        result = self._execute_patch(asset, operations, "remove_owner")
        result.old_value = asset.owner.fullyQualifiedName if asset.owner else None
        return result
    
    # =========================================================================
    # Custom Properties (Extension) Enrichment
    # =========================================================================
    
    def set_custom_property(
        self,
        asset: DiscoveredAsset,
        property_name: str,
        property_value: Any
    ) -> EnrichmentResult:
        """
        Set a custom property (extension field) on an asset.
        
        OM Custom Properties:
        - Stored in the "extension" object on entities
        - Must be defined in OM's Type settings before use
        - Support types: string, integer, markdown, date, enum, entity reference
        
        Path in JSON: /extension/{propertyName}
        
        Args:
            asset: The asset to update
            property_name: Name of the custom property (must exist in OM)
            property_value: Value to set (type must match property definition)
            
        Returns:
            EnrichmentResult
            
        Example:
            enricher.set_custom_property(
                table,
                "dataClassification",
                "Confidential"
            )
        """
        # The extension path may need to be initialized if empty
        # Use "add" which handles both create and update
        operations = [
            PatchOp(
                op=PatchOperation.ADD,
                path=f"/extension/{property_name}",
                value=property_value
            )
        ]
        
        old_value = None
        if asset.extension and property_name in asset.extension:
            old_value = asset.extension[property_name]
        
        result = self._execute_patch(asset, operations, "set_custom_property")
        result.field_changed = property_name
        result.old_value = old_value
        result.new_value = property_value
        return result
    
    def set_custom_properties(
        self,
        asset: DiscoveredAsset,
        properties: Dict[str, Any]
    ) -> List[EnrichmentResult]:
        """
        Set multiple custom properties in a single request.
        
        Args:
            asset: The asset to update
            properties: Dict of {property_name: value}
            
        Returns:
            List of EnrichmentResult (one per property)
        """
        operations = []
        results = []
        
        for prop_name, prop_value in properties.items():
            operations.append(
                PatchOp(
                    op=PatchOperation.ADD,
                    path=f"/extension/{prop_name}",
                    value=prop_value
                )
            )
        
        if operations:
            result = self._execute_patch(asset, operations, "set_custom_properties")
            
            for prop_name, prop_value in properties.items():
                old_value = None
                if asset.extension and prop_name in asset.extension:
                    old_value = asset.extension[prop_name]
                
                results.append(EnrichmentResult(
                    asset_fqn=asset.fullyQualifiedName,
                    asset_type=asset.asset_type,
                    operation="set_custom_property",
                    success=result.success,
                    field_changed=prop_name,
                    old_value=old_value,
                    new_value=prop_value,
                    error=result.error
                ))
        
        return results
    
    # =========================================================================
    # Glossary Term Linkage
    # =========================================================================
    
    def add_glossary_term(
        self,
        asset: DiscoveredAsset,
        term_fqn: str
    ) -> EnrichmentResult:
        """
        Link a glossary term to an asset.
        
        OM Glossary Structure:
        - Glossary: Top-level container (e.g., "BusinessGlossary")
        - Term: Individual term within glossary (e.g., "Customer")
        - Term FQN: "GlossaryName.TermName" (e.g., "BusinessGlossary.Customer")
        
        Glossary terms can have:
        - Definition (description)
        - Synonyms
        - Related terms
        - Tags
        
        Args:
            asset: The asset to link the term to
            term_fqn: Fully qualified name of the glossary term
            
        Returns:
            EnrichmentResult
        """
        # Check if term already linked
        existing_terms = [gt.fullyQualifiedName for gt in asset.glossary_terms if gt.fullyQualifiedName]
        if term_fqn in existing_terms:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_glossary_term",
                success=True,
                skipped=True,
                skip_reason=f"term_exists:{term_fqn}"
            )
        
        # Look up the glossary term to get its reference
        term_ref = self._resolve_glossary_term(term_fqn)
        if not term_ref:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_glossary_term",
                success=False,
                error=f"Glossary term not found: {term_fqn}"
            )
        
        # Glossary terms are added as tags with source="Glossary"
        tag_value = {
            "tagFQN": term_fqn,
            "labelType": "Manual",
            "state": "Confirmed",
            "source": "Glossary"  # This distinguishes from Classification tags
        }
        
        operations = [
            PatchOp(
                op=PatchOperation.ADD,
                path="/tags/-",
                value=tag_value
            )
        ]
        
        result = self._execute_patch(asset, operations, "add_glossary_term")
        result.new_value = term_fqn
        return result
    
    def _resolve_glossary_term(self, term_fqn: str) -> Optional[EntityReference]:
        """
        Look up a glossary term by FQN.
        """
        encoded_fqn = quote(term_fqn, safe='')
        path = f"/api/v1/glossaryTerms/name/{encoded_fqn}"
        
        try:
            response = self._client.get(path)
            if response.data:
                return EntityReference(
                    id=response.data.get('id', ''),
                    type='glossaryTerm',
                    name=response.data.get('name', ''),
                    fullyQualifiedName=response.data.get('fullyQualifiedName'),
                    description=response.data.get('description')
                )
        except NotFoundError:
            pass  # Term doesn't exist
        except OMAPIError as e:
            self._logger.log_error(
                event="glossary_term_lookup_error",
                error=e,
                details={"term_fqn": term_fqn}
            )
        
        return None
    
    # =========================================================================
    # Batch Enrichment Helpers
    # =========================================================================
    
    def apply_default_enrichments(
        self,
        asset: DiscoveredAsset
    ) -> List[EnrichmentResult]:
        """
        Apply configured default enrichments to an asset.
        
        Uses values from EnrichmentConfig:
        - default_owner_fqn
        - default_tags
        - custom_properties from file
        
        Returns:
            List of all enrichment results
        """
        results = []
        
        # Apply default owner
        if self._enrichment_config.default_owner_fqn:
            result = self.set_owner(
                asset,
                self._enrichment_config.default_owner_fqn,
                owner_type="team",
                overwrite=False
            )
            results.append(result)
        
        # Apply default tags
        if self._enrichment_config.default_tags:
            tag_results = self.add_tags(asset, self._enrichment_config.default_tags)
            results.extend(tag_results)
        
        # Apply custom properties from config file
        if self._custom_properties:
            prop_results = self.set_custom_properties(asset, self._custom_properties)
            results.extend(prop_results)
        
        return results
    
    def apply_glossary_mappings(
        self,
        asset: DiscoveredAsset
    ) -> List[EnrichmentResult]:
        """
        Apply glossary terms based on configured pattern mappings.
        
        Reads glossary_mappings.json and applies matching terms.
        Supports simple pattern matching on asset name/FQN.
        """
        results = []
        
        for pattern, term_fqn in self._glossary_mappings.items():
            # Simple pattern matching (case-insensitive contains)
            if pattern.lower() in asset.fullyQualifiedName.lower():
                result = self.add_glossary_term(asset, term_fqn)
                results.append(result)
        
        return results
    
    # =========================================================================
    # Auto-Provisioning Methods
    # =========================================================================
    
    def add_tag_with_auto_provision(
        self,
        asset: DiscoveredAsset,
        tag_fqn: str,
        tag_description: Optional[str] = None,
        classification_description: Optional[str] = None,
        label_type: str = "Manual",
        state: str = "Confirmed"
    ) -> EnrichmentResult:
        """
        Add a tag to an asset, auto-creating the tag and classification if they don't exist.
        
        This method first attempts to add the tag. If it fails because the tag
        doesn't exist, it will:
        1. Create the classification (if needed)
        2. Create the tag under the classification
        3. Retry adding the tag to the asset
        
        Args:
            asset: The asset to tag
            tag_fqn: Fully qualified tag name (e.g., "PII.Sensitive")
            tag_description: Optional description for the tag (used if created)
            classification_description: Optional description for the classification (used if created)
            label_type: How the tag was applied (Manual, Propagated, Automated)
            state: Tag state (Suggested, Confirmed)
            
        Returns:
            EnrichmentResult
        """
        # First, try to add the tag normally
        result = self.add_tag(asset, tag_fqn, label_type, state)
        
        # If successful or skipped (already exists), return
        if result.success:
            return result
        
        # Check if failure is due to tag not found
        error_lower = (result.error or "").lower()
        if "not found" not in error_lower and "does not exist" not in error_lower:
            # Different error, return as-is
            return result
        
        # Auto-provision the tag
        if not self._auto_provision:
            return result
        
        self._logger.log_enrichment(
            event="auto_provision_tag",
            asset_fqn=asset.fullyQualifiedName,
            asset_type=asset.asset_type.value,
            operation="auto_provision",
            status="in_progress",
            details={"tag_fqn": tag_fqn}
        )
        
        provision_result = self._provisioner.ensure_tag_exists(
            tag_fqn,
            tag_description=tag_description,
            classification_description=classification_description
        )
        
        if not provision_result.success:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_tag",
                success=False,
                error=f"Failed to auto-provision tag: {provision_result.error}"
            )
        
        # Log what was created
        if provision_result.created:
            self._logger.log_enrichment(
                event="tag_auto_created",
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type.value,
                operation="auto_provision",
                status="success",
                details={"tag_fqn": provision_result.fqn, "created": True}
            )
        
        # Retry adding the tag with the normalized FQN from provisioning
        return self.add_tag(asset, provision_result.fqn, label_type, state)
    
    def add_column_tag_with_auto_provision(
        self,
        asset: DiscoveredAsset,
        column_name: str,
        tag_fqn: str,
        tag_description: Optional[str] = None,
        classification_description: Optional[str] = None,
        label_type: str = "Manual",
        state: str = "Confirmed"
    ) -> EnrichmentResult:
        """
        Add a tag to a column, auto-creating the tag and classification if they don't exist.
        
        Args:
            asset: The table asset containing the column
            column_name: Name of the column to tag
            tag_fqn: Fully qualified tag name (e.g., "PII.Email")
            tag_description: Optional description for the tag (used if created)
            classification_description: Optional description for the classification (used if created)
            label_type: How the tag was applied
            state: Tag state
            
        Returns:
            EnrichmentResult
        """
        # First, try to add the tag normally
        result = self.add_column_tag(asset, column_name, tag_fqn, label_type, state)
        
        # If successful or skipped, return
        if result.success:
            return result
        
        # Check if failure is due to tag not found
        error_lower = (result.error or "").lower()
        if "not found" not in error_lower and "does not exist" not in error_lower:
            # Could be "column not found" - return as-is
            return result
        
        # Skip if column not found
        if "column" in error_lower:
            return result
        
        # Auto-provision the tag
        if not self._auto_provision:
            return result
        
        self._logger.log_enrichment(
            event="auto_provision_column_tag",
            asset_fqn=asset.fullyQualifiedName,
            asset_type=asset.asset_type.value,
            operation="auto_provision",
            status="in_progress",
            details={"column": column_name, "tag_fqn": tag_fqn}
        )
        
        provision_result = self._provisioner.ensure_tag_exists(
            tag_fqn,
            tag_description=tag_description,
            classification_description=classification_description
        )
        
        if not provision_result.success:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_column_tag",
                success=False,
                error=f"Failed to auto-provision tag: {provision_result.error}"
            )
        
        if provision_result.created:
            self._logger.log_enrichment(
                event="tag_auto_created",
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type.value,
                operation="auto_provision",
                status="success",
                details={"column": column_name, "tag_fqn": provision_result.fqn, "created": True}
            )
        
        # Retry adding the tag to the column with the normalized FQN from provisioning
        return self.add_column_tag(asset, column_name, provision_result.fqn, label_type, state)
    
    def add_glossary_term_with_auto_provision(
        self,
        asset: DiscoveredAsset,
        term_fqn: str,
        term_description: Optional[str] = None,
        glossary_description: Optional[str] = None
    ) -> EnrichmentResult:
        """
        Link a glossary term to an asset, auto-creating the term and glossary if they don't exist.
        
        Args:
            asset: The asset to link the term to
            term_fqn: Fully qualified name of the glossary term (e.g., "BusinessGlossary.Customer")
            term_description: Optional description for the term (used if created)
            glossary_description: Optional description for the glossary (used if created)
            
        Returns:
            EnrichmentResult
        """
        # First, try to add the glossary term normally
        result = self.add_glossary_term(asset, term_fqn)
        
        # If successful or skipped, return
        if result.success:
            return result
        
        # Check if failure is due to term not found
        error_lower = (result.error or "").lower()
        if "not found" not in error_lower and "does not exist" not in error_lower:
            return result
        
        # Auto-provision the glossary term
        if not self._auto_provision:
            return result
        
        self._logger.log_enrichment(
            event="auto_provision_glossary_term",
            asset_fqn=asset.fullyQualifiedName,
            asset_type=asset.asset_type.value,
            operation="auto_provision",
            status="in_progress",
            details={"term_fqn": term_fqn}
        )
        
        provision_result = self._provisioner.ensure_glossary_term_exists(
            term_fqn,
            term_description=term_description,
            glossary_description=glossary_description
        )
        
        if not provision_result.success:
            return EnrichmentResult(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type,
                operation="add_glossary_term",
                success=False,
                error=f"Failed to auto-provision glossary term: {provision_result.error}"
            )
        
        if provision_result.created:
            self._logger.log_enrichment(
                event="glossary_term_auto_created",
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type.value,
                operation="auto_provision",
                status="success",
                details={"term_fqn": provision_result.fqn, "created": True}
            )
        
        # Retry adding the glossary term with the normalized FQN from provisioning
        return self.add_glossary_term(asset, provision_result.fqn)
    
    def enrich_columns_with_auto_provision(
        self,
        asset: DiscoveredAsset,
        column_enrichments: List[Dict[str, Any]],
        overwrite_descriptions: bool = False
    ) -> List[EnrichmentResult]:
        """
        Enrich multiple columns with descriptions, tags, and glossary terms,
        auto-creating any missing tags or glossary terms.
        
        Args:
            asset: The table asset
            column_enrichments: List of dicts with keys:
                - column_name: Name of column
                - description: Optional description
                - suggested_tags: Optional list of tag FQNs
                - suggested_glossary_terms: Optional list of glossary term FQNs
                - tag_descriptions: Optional dict mapping tag FQN to description
                - term_descriptions: Optional dict mapping term FQN to description
            overwrite_descriptions: Whether to overwrite existing descriptions
            
        Returns:
            List of EnrichmentResult
        """
        results = []
        
        for col_data in column_enrichments:
            col_name = col_data.get('column_name', '')
            description = col_data.get('description')
            tags = col_data.get('suggested_tags', [])
            glossary_terms = col_data.get('suggested_glossary_terms', [])
            tag_descriptions = col_data.get('tag_descriptions', {})
            term_descriptions = col_data.get('term_descriptions', {})
            
            # Add description if provided
            if description:
                result = self.add_column_description(
                    asset, col_name, description, overwrite=overwrite_descriptions
                )
                results.append(result)
            
            # Add tags with auto-provisioning
            for tag_fqn in tags:
                result = self.add_column_tag_with_auto_provision(
                    asset, 
                    col_name, 
                    tag_fqn,
                    tag_description=tag_descriptions.get(tag_fqn)
                )
                results.append(result)
            
            # Add glossary terms with auto-provisioning
            for term_fqn in glossary_terms:
                # Glossary terms are typically added at the table level, not column level
                # But we can support column-level glossary terms via tags
                result = self.add_glossary_term_with_auto_provision(
                    asset,
                    term_fqn,
                    term_description=term_descriptions.get(term_fqn)
                )
                results.append(result)
        
        return results
    
    def get_provisioner(self) -> AssetProvisioner:
        """Get the underlying asset provisioner for direct access."""
        return self._provisioner


def create_enricher(
    client: ProxyAwareClient,
    config: AgentConfig,
    logger: Optional[EnrichmentLogger] = None,
    auto_provision: bool = True
) -> MetadataEnricher:
    """Factory function to create a MetadataEnricher instance."""
    return MetadataEnricher(client, config, logger, auto_provision=auto_provision)
