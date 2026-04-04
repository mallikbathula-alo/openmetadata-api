"""
OpenMetadata Asset Provisioner
==============================

This module handles auto-provisioning of Classifications, Tags, Glossaries, 
and Glossary Terms in OpenMetadata when they don't exist.

When enriching columns/tables with tags or glossary terms that don't exist yet,
this module will:
1. Parse the FQN to identify parent objects
2. Create parent objects (Classification/Glossary) if missing
3. Create child objects (Tag/GlossaryTerm) if missing
4. Return references for use in enrichment

OpenMetadata Tag Structure:
- Classification (category): e.g., "PII", "DataTier", "Security"
- Tag (under classification): e.g., "PII.Sensitive", "PII.Email", "DataTier.Tier1"

OpenMetadata Glossary Structure:
- Glossary (top-level): e.g., "BusinessGlossary", "TechnicalGlossary"
- GlossaryTerm (under glossary): e.g., "BusinessGlossary.Customer", "BusinessGlossary.Order"
"""

import logging
from typing import Optional, Dict, Any, Tuple
from dataclasses import dataclass
from urllib.parse import quote
from enum import Enum

from .http_client import ProxyAwareClient, NotFoundError, OMAPIError


class AssetType(Enum):
    """Types of assets that can be provisioned."""
    CLASSIFICATION = "classification"
    TAG = "tag"
    GLOSSARY = "glossary"
    GLOSSARY_TERM = "glossaryTerm"


@dataclass
class ProvisionResult:
    """Result of a provisioning operation."""
    success: bool
    asset_type: AssetType
    fqn: str
    created: bool = False
    already_exists: bool = False
    error: Optional[str] = None
    asset_id: Optional[str] = None
    

class AssetProvisioner:
    """
    Service for auto-provisioning Classifications, Tags, Glossaries, and Glossary Terms.
    
    Usage:
        provisioner = AssetProvisioner(client, logger)
        
        # Ensure a tag exists (creates classification and tag if needed)
        result = provisioner.ensure_tag_exists("PII.Sensitive", description="Sensitive PII data")
        
        # Ensure a glossary term exists (creates glossary and term if needed)
        result = provisioner.ensure_glossary_term_exists(
            "BusinessGlossary.Customer", 
            description="A customer who has made a purchase"
        )
    """
    
    def __init__(
        self,
        client: ProxyAwareClient,
        logger: Optional[logging.Logger] = None
    ):
        self._client = client
        self._logger = logger or logging.getLogger(__name__)
        
        # Cache to avoid repeated lookups
        self._classification_cache: Dict[str, str] = {}  # name -> id
        self._tag_cache: Dict[str, str] = {}  # fqn -> id
        self._glossary_cache: Dict[str, str] = {}  # name -> id
        self._term_cache: Dict[str, str] = {}  # fqn -> id
    
    # =========================================================================
    # Classification & Tag Provisioning
    # =========================================================================
    
    def ensure_tag_exists(
        self,
        tag_fqn: str,
        tag_description: Optional[str] = None,
        classification_description: Optional[str] = None,
        default_classification: str = "AutoTags"
    ) -> ProvisionResult:
        """
        Ensure a tag exists in OpenMetadata, creating it if necessary.
        
        Tag FQN format: "Classification.TagName" (e.g., "PII.Sensitive")
        
        If tag_fqn does not contain a dot, it will be treated as:
        - First, check if a classification with that exact name exists
        - If so, assume it's "TagName.TagName" format
        - Otherwise, use default_classification (e.g., "AutoTags.TagName")
        
        This will:
        1. Parse the FQN to get classification name and tag name
        2. Create the classification if it doesn't exist
        3. Create the tag under the classification if it doesn't exist
        
        Args:
            tag_fqn: Fully qualified tag name (e.g., "PII.Sensitive") or simple name (e.g., "Internal")
            tag_description: Optional description for the tag
            classification_description: Optional description for the classification
            default_classification: Classification to use if tag_fqn has no dot (default: "AutoTags")
            
        Returns:
            ProvisionResult with success status and asset info
        """
        # Parse the tag FQN - handle both "Classification.Tag" and simple "Tag" formats
        parts = tag_fqn.split(".", 1)
        if len(parts) == 1:
            # Single part - could be just a tag name without classification
            simple_name = parts[0].strip()
            if not simple_name:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.TAG,
                    fqn=tag_fqn,
                    error=f"Invalid tag: empty tag name"
                )
            
            # Check if a classification with this name exists (e.g., "PII" might have "PII.PII")
            exists, _ = self._check_classification_exists(simple_name)
            if exists:
                # Use ClassificationName.TagName format (e.g., "Internal" -> "Internal.Internal")
                classification_name = simple_name
                tag_name = simple_name
                tag_fqn = f"{classification_name}.{tag_name}"
            else:
                # Use default classification (e.g., "Internal" -> "AutoTags.Internal")
                classification_name = default_classification
                tag_name = simple_name
                tag_fqn = f"{classification_name}.{tag_name}"
                
            self._logger.info(f"Normalized tag FQN: '{parts[0]}' -> '{tag_fqn}'")
        else:
            classification_name = parts[0].strip()
            tag_name = parts[1].strip()
            
            if not classification_name or not tag_name:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.TAG,
                    fqn=tag_fqn,
                    error=f"Invalid tag FQN format: {tag_fqn}. Classification and tag name cannot be empty."
                )
        
        # Check cache first
        if tag_fqn in self._tag_cache:
            return ProvisionResult(
                success=True,
                asset_type=AssetType.TAG,
                fqn=tag_fqn,
                already_exists=True,
                asset_id=self._tag_cache[tag_fqn]
            )
        
        # Step 1: Ensure classification exists
        classification_result = self._ensure_classification_exists(
            classification_name, 
            classification_description
        )
        if not classification_result.success:
            return ProvisionResult(
                success=False,
                asset_type=AssetType.TAG,
                fqn=tag_fqn,
                error=f"Failed to ensure classification: {classification_result.error}"
            )
        
        # Step 2: Check if tag already exists
        tag_exists, tag_id = self._check_tag_exists(tag_fqn)
        if tag_exists:
            self._tag_cache[tag_fqn] = tag_id
            return ProvisionResult(
                success=True,
                asset_type=AssetType.TAG,
                fqn=tag_fqn,
                already_exists=True,
                asset_id=tag_id
            )
        
        # Step 3: Create the tag
        return self._create_tag(
            classification_name,
            tag_name,
            tag_fqn,
            tag_description
        )
    
    def _ensure_classification_exists(
        self,
        name: str,
        description: Optional[str] = None
    ) -> ProvisionResult:
        """Ensure a classification exists, creating it if necessary."""
        
        # Check cache
        if name in self._classification_cache:
            return ProvisionResult(
                success=True,
                asset_type=AssetType.CLASSIFICATION,
                fqn=name,
                already_exists=True,
                asset_id=self._classification_cache[name]
            )
        
        # Check if exists in API
        exists, classification_id = self._check_classification_exists(name)
        if exists:
            self._classification_cache[name] = classification_id
            return ProvisionResult(
                success=True,
                asset_type=AssetType.CLASSIFICATION,
                fqn=name,
                already_exists=True,
                asset_id=classification_id
            )
        
        # Create new classification
        return self._create_classification(name, description)
    
    def _check_classification_exists(self, name: str) -> Tuple[bool, Optional[str]]:
        """Check if a classification exists and return its ID."""
        encoded_name = quote(name, safe='')
        path = f"/api/v1/classifications/name/{encoded_name}"
        
        try:
            response = self._client.get(path)
            if response.is_success and response.data:
                return True, response.data.get('id')
        except NotFoundError:
            return False, None
        except OMAPIError as e:
            self._logger.warning(f"Error checking classification {name}: {e}")
            return False, None
        
        return False, None
    
    def _create_classification(
        self,
        name: str,
        description: Optional[str] = None
    ) -> ProvisionResult:
        """Create a new classification."""
        payload = {
            "name": name,
            "description": description or f"Classification for {name} tags",
            "mutuallyExclusive": False
        }
        
        try:
            response = self._client.post("/api/v1/classifications", json_data=payload)
            if response.is_success and response.data:
                classification_id = response.data.get('id')
                self._classification_cache[name] = classification_id
                self._logger.info(f"Created classification: {name}")
                return ProvisionResult(
                    success=True,
                    asset_type=AssetType.CLASSIFICATION,
                    fqn=name,
                    created=True,
                    asset_id=classification_id
                )
            else:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.CLASSIFICATION,
                    fqn=name,
                    error=f"API returned error: {response.raw_text}"
                )
        except OMAPIError as e:
            # Check if it's a "already exists" error
            if "already exists" in str(e).lower():
                exists, classification_id = self._check_classification_exists(name)
                if exists:
                    self._classification_cache[name] = classification_id
                    return ProvisionResult(
                        success=True,
                        asset_type=AssetType.CLASSIFICATION,
                        fqn=name,
                        already_exists=True,
                        asset_id=classification_id
                    )
            return ProvisionResult(
                success=False,
                asset_type=AssetType.CLASSIFICATION,
                fqn=name,
                error=str(e)
            )
    
    def _check_tag_exists(self, tag_fqn: str) -> Tuple[bool, Optional[str]]:
        """Check if a tag exists and return its ID."""
        encoded_fqn = quote(tag_fqn, safe='')
        path = f"/api/v1/tags/name/{encoded_fqn}"
        
        try:
            response = self._client.get(path)
            if response.is_success and response.data:
                return True, response.data.get('id')
        except NotFoundError:
            return False, None
        except OMAPIError as e:
            self._logger.warning(f"Error checking tag {tag_fqn}: {e}")
            return False, None
        
        return False, None
    
    def _create_tag(
        self,
        classification_name: str,
        tag_name: str,
        tag_fqn: str,
        description: Optional[str] = None
    ) -> ProvisionResult:
        """Create a new tag under a classification."""
        payload = {
            "name": tag_name,
            "description": description or f"Auto-created tag: {tag_name}",
            "classification": classification_name
        }
        
        try:
            response = self._client.post("/api/v1/tags", json_data=payload)
            if response.is_success and response.data:
                tag_id = response.data.get('id')
                self._tag_cache[tag_fqn] = tag_id
                self._logger.info(f"Created tag: {tag_fqn}")
                return ProvisionResult(
                    success=True,
                    asset_type=AssetType.TAG,
                    fqn=tag_fqn,
                    created=True,
                    asset_id=tag_id
                )
            else:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.TAG,
                    fqn=tag_fqn,
                    error=f"API returned error: {response.raw_text}"
                )
        except OMAPIError as e:
            # Check if it's a "already exists" error
            if "already exists" in str(e).lower():
                exists, tag_id = self._check_tag_exists(tag_fqn)
                if exists:
                    self._tag_cache[tag_fqn] = tag_id
                    return ProvisionResult(
                        success=True,
                        asset_type=AssetType.TAG,
                        fqn=tag_fqn,
                        already_exists=True,
                        asset_id=tag_id
                    )
            return ProvisionResult(
                success=False,
                asset_type=AssetType.TAG,
                fqn=tag_fqn,
                error=str(e)
            )
    
    # =========================================================================
    # Glossary & Glossary Term Provisioning
    # =========================================================================
    
    def ensure_glossary_term_exists(
        self,
        term_fqn: str,
        term_description: Optional[str] = None,
        glossary_description: Optional[str] = None,
        default_glossary: str = "AutoGlossary"
    ) -> ProvisionResult:
        """
        Ensure a glossary term exists in OpenMetadata, creating it if necessary.
        
        Term FQN format: "Glossary.TermName" (e.g., "BusinessGlossary.Customer")
        
        If term_fqn does not contain a dot, it will use default_glossary
        (e.g., "Customer" -> "AutoGlossary.Customer")
        
        This will:
        1. Parse the FQN to get glossary name and term name
        2. Create the glossary if it doesn't exist
        3. Create the term under the glossary if it doesn't exist
        
        Args:
            term_fqn: Fully qualified term name (e.g., "BusinessGlossary.Customer") or simple name
            term_description: Optional description for the term
            glossary_description: Optional description for the glossary
            default_glossary: Glossary to use if term_fqn has no dot (default: "AutoGlossary")
            
        Returns:
            ProvisionResult with success status and asset info
        """
        # Parse the term FQN - handle both "Glossary.Term" and simple "Term" formats
        parts = term_fqn.split(".", 1)
        if len(parts) == 1:
            # Single part - just a term name without glossary prefix
            simple_name = parts[0].strip()
            if not simple_name:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.GLOSSARY_TERM,
                    fqn=term_fqn,
                    error=f"Invalid term: empty term name"
                )
            
            # Use default glossary
            glossary_name = default_glossary
            term_name = simple_name
            term_fqn = f"{glossary_name}.{term_name}"
            self._logger.info(f"Normalized term FQN: '{parts[0]}' -> '{term_fqn}'")
        else:
            glossary_name = parts[0].strip()
            term_name = parts[1].strip()
            
            if not glossary_name or not term_name:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.GLOSSARY_TERM,
                    fqn=term_fqn,
                    error=f"Invalid term FQN format: {term_fqn}. Glossary and term name cannot be empty."
                )
        
        # Check cache first
        if term_fqn in self._term_cache:
            return ProvisionResult(
                success=True,
                asset_type=AssetType.GLOSSARY_TERM,
                fqn=term_fqn,
                already_exists=True,
                asset_id=self._term_cache[term_fqn]
            )
        
        # Step 1: Ensure glossary exists
        glossary_result = self._ensure_glossary_exists(glossary_name, glossary_description)
        if not glossary_result.success:
            return ProvisionResult(
                success=False,
                asset_type=AssetType.GLOSSARY_TERM,
                fqn=term_fqn,
                error=f"Failed to ensure glossary: {glossary_result.error}"
            )
        
        # Step 2: Check if term already exists
        term_exists, term_id = self._check_glossary_term_exists(term_fqn)
        if term_exists:
            self._term_cache[term_fqn] = term_id
            return ProvisionResult(
                success=True,
                asset_type=AssetType.GLOSSARY_TERM,
                fqn=term_fqn,
                already_exists=True,
                asset_id=term_id
            )
        
        # Step 3: Create the term
        return self._create_glossary_term(
            glossary_name,
            term_name,
            term_fqn,
            term_description
        )
    
    def _ensure_glossary_exists(
        self,
        name: str,
        description: Optional[str] = None
    ) -> ProvisionResult:
        """Ensure a glossary exists, creating it if necessary."""
        
        # Check cache
        if name in self._glossary_cache:
            return ProvisionResult(
                success=True,
                asset_type=AssetType.GLOSSARY,
                fqn=name,
                already_exists=True,
                asset_id=self._glossary_cache[name]
            )
        
        # Check if exists in API
        exists, glossary_id = self._check_glossary_exists(name)
        if exists:
            self._glossary_cache[name] = glossary_id
            return ProvisionResult(
                success=True,
                asset_type=AssetType.GLOSSARY,
                fqn=name,
                already_exists=True,
                asset_id=glossary_id
            )
        
        # Create new glossary
        return self._create_glossary(name, description)
    
    def _check_glossary_exists(self, name: str) -> Tuple[bool, Optional[str]]:
        """Check if a glossary exists and return its ID."""
        encoded_name = quote(name, safe='')
        path = f"/api/v1/glossaries/name/{encoded_name}"
        
        try:
            response = self._client.get(path)
            if response.is_success and response.data:
                return True, response.data.get('id')
        except NotFoundError:
            return False, None
        except OMAPIError as e:
            self._logger.warning(f"Error checking glossary {name}: {e}")
            return False, None
        
        return False, None
    
    def _create_glossary(
        self,
        name: str,
        description: Optional[str] = None
    ) -> ProvisionResult:
        """Create a new glossary."""
        payload = {
            "name": name,
            "displayName": name,
            "description": description or f"Auto-created glossary: {name}",
            "mutuallyExclusive": False
        }
        
        try:
            response = self._client.post("/api/v1/glossaries", json_data=payload)
            if response.is_success and response.data:
                glossary_id = response.data.get('id')
                self._glossary_cache[name] = glossary_id
                self._logger.info(f"Created glossary: {name}")
                return ProvisionResult(
                    success=True,
                    asset_type=AssetType.GLOSSARY,
                    fqn=name,
                    created=True,
                    asset_id=glossary_id
                )
            else:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.GLOSSARY,
                    fqn=name,
                    error=f"API returned error: {response.raw_text}"
                )
        except OMAPIError as e:
            # Check if it's a "already exists" error
            if "already exists" in str(e).lower():
                exists, glossary_id = self._check_glossary_exists(name)
                if exists:
                    self._glossary_cache[name] = glossary_id
                    return ProvisionResult(
                        success=True,
                        asset_type=AssetType.GLOSSARY,
                        fqn=name,
                        already_exists=True,
                        asset_id=glossary_id
                    )
            return ProvisionResult(
                success=False,
                asset_type=AssetType.GLOSSARY,
                fqn=name,
                error=str(e)
            )
    
    def _check_glossary_term_exists(self, term_fqn: str) -> Tuple[bool, Optional[str]]:
        """Check if a glossary term exists and return its ID."""
        encoded_fqn = quote(term_fqn, safe='')
        path = f"/api/v1/glossaryTerms/name/{encoded_fqn}"
        
        try:
            response = self._client.get(path)
            if response.is_success and response.data:
                return True, response.data.get('id')
        except NotFoundError:
            return False, None
        except OMAPIError as e:
            self._logger.warning(f"Error checking glossary term {term_fqn}: {e}")
            return False, None
        
        return False, None
    
    def _create_glossary_term(
        self,
        glossary_name: str,
        term_name: str,
        term_fqn: str,
        description: Optional[str] = None
    ) -> ProvisionResult:
        """Create a new glossary term under a glossary."""
        
        # Need to get the glossary reference
        glossary_id = self._glossary_cache.get(glossary_name)
        if not glossary_id:
            exists, glossary_id = self._check_glossary_exists(glossary_name)
            if not exists:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.GLOSSARY_TERM,
                    fqn=term_fqn,
                    error=f"Glossary {glossary_name} not found"
                )
            self._glossary_cache[glossary_name] = glossary_id
        
        payload = {
            "name": term_name,
            "displayName": term_name,
            "description": description or f"Auto-created term: {term_name}",
            "glossary": glossary_name
        }
        
        try:
            response = self._client.post("/api/v1/glossaryTerms", json_data=payload)
            if response.is_success and response.data:
                term_id = response.data.get('id')
                self._term_cache[term_fqn] = term_id
                self._logger.info(f"Created glossary term: {term_fqn}")
                return ProvisionResult(
                    success=True,
                    asset_type=AssetType.GLOSSARY_TERM,
                    fqn=term_fqn,
                    created=True,
                    asset_id=term_id
                )
            else:
                return ProvisionResult(
                    success=False,
                    asset_type=AssetType.GLOSSARY_TERM,
                    fqn=term_fqn,
                    error=f"API returned error: {response.raw_text}"
                )
        except OMAPIError as e:
            # Check if it's a "already exists" error
            if "already exists" in str(e).lower():
                exists, term_id = self._check_glossary_term_exists(term_fqn)
                if exists:
                    self._term_cache[term_fqn] = term_id
                    return ProvisionResult(
                        success=True,
                        asset_type=AssetType.GLOSSARY_TERM,
                        fqn=term_fqn,
                        already_exists=True,
                        asset_id=term_id
                    )
            return ProvisionResult(
                success=False,
                asset_type=AssetType.GLOSSARY_TERM,
                fqn=term_fqn,
                error=str(e)
            )
    
    # =========================================================================
    # Batch Operations
    # =========================================================================
    
    def ensure_tags_exist(
        self,
        tag_fqns: list[str],
        descriptions: Optional[Dict[str, str]] = None
    ) -> Dict[str, ProvisionResult]:
        """
        Ensure multiple tags exist.
        
        Args:
            tag_fqns: List of tag FQNs to ensure exist
            descriptions: Optional dict mapping tag FQN to description
            
        Returns:
            Dict mapping tag FQN to ProvisionResult
        """
        descriptions = descriptions or {}
        results = {}
        
        for tag_fqn in tag_fqns:
            results[tag_fqn] = self.ensure_tag_exists(
                tag_fqn,
                tag_description=descriptions.get(tag_fqn)
            )
        
        return results
    
    def ensure_glossary_terms_exist(
        self,
        term_fqns: list[str],
        descriptions: Optional[Dict[str, str]] = None
    ) -> Dict[str, ProvisionResult]:
        """
        Ensure multiple glossary terms exist.
        
        Args:
            term_fqns: List of term FQNs to ensure exist
            descriptions: Optional dict mapping term FQN to description
            
        Returns:
            Dict mapping term FQN to ProvisionResult
        """
        descriptions = descriptions or {}
        results = {}
        
        for term_fqn in term_fqns:
            results[term_fqn] = self.ensure_glossary_term_exists(
                term_fqn,
                term_description=descriptions.get(term_fqn)
            )
        
        return results
    
    def clear_cache(self):
        """Clear all cached asset information."""
        self._classification_cache.clear()
        self._tag_cache.clear()
        self._glossary_cache.clear()
        self._term_cache.clear()


def create_provisioner(
    client: ProxyAwareClient,
    logger: Optional[logging.Logger] = None
) -> AssetProvisioner:
    """Factory function to create an AssetProvisioner instance."""
    return AssetProvisioner(client, logger)
