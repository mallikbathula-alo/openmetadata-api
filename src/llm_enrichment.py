"""
OpenMetadata Enrichment Agent - LLM-Powered Enrichment Module
==============================================================

This module uses Anthropic's Claude LLM to intelligently generate metadata
enrichments including descriptions, sensitivity classifications, tags,
and glossary term suggestions.

Key Capabilities:
- Generate human-readable descriptions for tables and columns
- Detect PII/sensitive data based on column names and types
- Suggest appropriate tags and classifications
- Recommend glossary term linkages
- Batch processing for efficiency

The LLM analyzes:
- Entity names (table, column names)
- Data types
- Existing metadata (if any)
- Schema context (database, schema names)
- Sample patterns in naming conventions

Usage:
    from src.llm_enrichment import LLMEnricher, LLMConfig
    
    llm_config = LLMConfig.from_env()
    llm_enricher = LLMEnricher(llm_config)
    
    # Generate enrichments for a table
    enrichments = llm_enricher.enrich_table(asset)
    
    # Generate column-level enrichments
    column_enrichments = llm_enricher.enrich_columns(asset)
"""

import os
import json
import re
from typing import Optional, List, Dict, Any, Union
from dataclasses import dataclass, field
from enum import Enum
import logging

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False

from .discovery import DiscoveredAsset, AssetType


class SensitivityLevel(Enum):
    """Data sensitivity classification levels."""
    PUBLIC = "Public"
    INTERNAL = "Internal"
    CONFIDENTIAL = "Confidential"
    RESTRICTED = "Restricted"
    PII = "PII"
    PII_SENSITIVE = "PII.Sensitive"
    PHI = "PHI"  # Protected Health Information
    PCI = "PCI"  # Payment Card Industry


@dataclass
class LLMConfig:
    """
    Configuration for Anthropic LLM integration.
    
    All values are loaded from environment variables via from_env().
    Do not instantiate directly - use LLMConfig.from_env() instead.
    
    Environment Variables:
        ANTHROPIC_API_KEY: Anthropic API key (required)
        ANTHROPIC_MODEL: Claude model to use
        LLM_MAX_TOKENS: Maximum tokens in response
        LLM_TEMPERATURE: Creativity level (0.0 = deterministic, 1.0 = creative)
        LLM_TIMEOUT_SECONDS: API request timeout in seconds
        LLM_MAX_REQUESTS_PER_MINUTE: Rate limiting
        LLM_GENERATE_DESCRIPTIONS: Whether to generate descriptions
        LLM_DETECT_SENSITIVITY: Whether to detect PII/sensitivity
        LLM_SUGGEST_TAGS: Whether to suggest tags
        LLM_SUGGEST_GLOSSARY_TERMS: Whether to suggest glossary terms
        LLM_ENRICH_COLUMNS: Whether to enrich columns
        LLM_ORGANIZATION_CONTEXT: Business context for better suggestions
        LLM_AVAILABLE_TAGS: Comma-separated list of existing tags
        LLM_AVAILABLE_GLOSSARY_TERMS: Comma-separated list of existing glossary terms
    """
    api_key: str
    model: str
    max_tokens: int
    temperature: float
    timeout: float
    max_requests_per_minute: int
    generate_descriptions: bool
    detect_sensitivity: bool
    suggest_tags: bool
    suggest_glossary_terms: bool
    enrich_columns: bool
    organization_context: str
    available_tags: List[str]
    available_glossary_terms: List[str]
    
    @classmethod
    def from_env(cls) -> 'LLMConfig':
        """
        Load LLM configuration from environment variables.
        
        This is the only supported way to create an LLMConfig instance.
        All defaults are defined here to avoid duplication with .env file.
        """
        api_key = os.getenv('ANTHROPIC_API_KEY')
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY environment variable is required")
        
        # Parse available tags/terms from comma-separated env vars
        available_tags = []
        if os.getenv('LLM_AVAILABLE_TAGS'):
            available_tags = [t.strip() for t in os.getenv('LLM_AVAILABLE_TAGS', '').split(',') if t.strip()]
        
        available_glossary = []
        if os.getenv('LLM_AVAILABLE_GLOSSARY_TERMS'):
            available_glossary = [t.strip() for t in os.getenv('LLM_AVAILABLE_GLOSSARY_TERMS', '').split(',') if t.strip()]
        
        return cls(
            api_key=api_key,
            model=os.getenv('ANTHROPIC_MODEL', 'claude-sonnet-4-20250514'),
            max_tokens=int(os.getenv('LLM_MAX_TOKENS', '4096')),
            temperature=float(os.getenv('LLM_TEMPERATURE', '0.3')),
            timeout=float(os.getenv('LLM_TIMEOUT_SECONDS', '60')),
            max_requests_per_minute=int(os.getenv('LLM_MAX_REQUESTS_PER_MINUTE', '50')),
            generate_descriptions=os.getenv('LLM_GENERATE_DESCRIPTIONS', 'true').lower() == 'true',
            detect_sensitivity=os.getenv('LLM_DETECT_SENSITIVITY', 'true').lower() == 'true',
            suggest_tags=os.getenv('LLM_SUGGEST_TAGS', 'true').lower() == 'true',
            suggest_glossary_terms=os.getenv('LLM_SUGGEST_GLOSSARY_TERMS', 'true').lower() == 'true',
            enrich_columns=os.getenv('LLM_ENRICH_COLUMNS', 'true').lower() == 'true',
            organization_context=os.getenv('LLM_ORGANIZATION_CONTEXT', ''),
            available_tags=available_tags,
            available_glossary_terms=available_glossary
        )


@dataclass
class ColumnEnrichment:
    """
    LLM-generated enrichment for a single column.
    
    Contains suggested metadata that can be applied to a column.
    """
    column_name: str
    description: Optional[str] = None
    sensitivity: Optional[SensitivityLevel] = None
    suggested_tags: List[str] = field(default_factory=list)
    suggested_glossary_terms: List[str] = field(default_factory=list)
    data_classification: Optional[str] = None
    confidence: float = 0.0  # 0.0 to 1.0
    reasoning: Optional[str] = None  # LLM's explanation


@dataclass
class TableEnrichment:
    """
    LLM-generated enrichment for a table (or other asset).
    
    Contains suggested metadata for the table and optionally its columns.
    """
    asset_fqn: str
    asset_type: str
    
    # Table-level enrichments
    description: Optional[str] = None
    suggested_tags: List[str] = field(default_factory=list)
    suggested_glossary_terms: List[str] = field(default_factory=list)
    data_domain: Optional[str] = None  # e.g., "Sales", "Marketing", "Finance"
    data_tier: Optional[str] = None    # e.g., "Tier1" (critical), "Tier2", "Tier3"
    
    # Column-level enrichments
    column_enrichments: List[ColumnEnrichment] = field(default_factory=list)
    
    # Metadata about the enrichment
    confidence: float = 0.0
    model_used: str = ""
    tokens_used: int = 0
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "asset_fqn": self.asset_fqn,
            "asset_type": self.asset_type,
            "description": self.description,
            "suggested_tags": self.suggested_tags,
            "suggested_glossary_terms": self.suggested_glossary_terms,
            "data_domain": self.data_domain,
            "data_tier": self.data_tier,
            "column_enrichments": [
                {
                    "column_name": c.column_name,
                    "description": c.description,
                    "sensitivity": c.sensitivity.value if c.sensitivity else None,
                    "suggested_tags": c.suggested_tags,
                    "suggested_glossary_terms": c.suggested_glossary_terms,
                    "data_classification": c.data_classification,
                    "confidence": c.confidence
                }
                for c in self.column_enrichments
            ],
            "confidence": self.confidence,
            "model_used": self.model_used,
            "tokens_used": self.tokens_used
        }


class LLMEnricher:
    """
    LLM-powered metadata enrichment using Anthropic Claude.
    
    This class handles:
    - Building prompts with asset context
    - Calling Claude API
    - Parsing structured responses
    - Suggesting appropriate metadata enrichments
    
    The LLM is instructed to output structured JSON that maps directly
    to OpenMetadata's expected formats.
    
    Usage:
        config = LLMConfig.from_env()
        enricher = LLMEnricher(config)
        
        # Enrich a table
        table_enrichment = enricher.enrich_table(discovered_asset)
        
        # Apply to OpenMetadata
        for tag in table_enrichment.suggested_tags:
            om_enricher.add_tag(asset, tag)
    """
    
    # System prompt that instructs Claude on how to analyze metadata
    SYSTEM_PROMPT = """You are a data governance expert helping to enrich metadata in a data catalog for a RETAIL COMPANY.
Your task is to analyze database tables, columns, and other data assets to suggest:
1. Clear, concise descriptions
2. Data sensitivity/classification (PII, confidential, etc.)
3. Appropriate tags for categorization
4. **Business glossary terms** - This is critical for data governance!

Guidelines:
- Descriptions should be 1-3 sentences, written for business users
- Be conservative with PII/sensitivity detection - only flag when confident
- Base suggestions on naming conventions, data types, and context
- Use standard classifications: Public, Internal, Confidential, Restricted, PII, PHI, PCI
- Always respond with valid JSON matching the requested schema
- If uncertain, indicate lower confidence scores

**RETAIL & CUSTOMER 360 CONTEXT:**
This is a retail dataset with focus on:
- CUSTOMER 360: Unified customer profiles, purchase history, preferences, customer journey, segmentation
- PAID MARKETING & CAMPAIGNS: Ad spend, attribution, ROAS, CPA, CAC, impressions, clicks, conversions, channels (Meta, Google, TikTok), UTM tracking, audience targeting, retargeting
- LOYALTY PROGRAM: Points, tiers (Bronze/Silver/Gold/Platinum), rewards, redemptions, member status, tier progression
- E-COMMERCE: Orders, AOV, GMV, cart, checkout, abandonment, transactions

**BUSINESS GLOSSARY TERM GUIDELINES (CRITICAL):**
- Suggest glossary terms for EVERY business concept you identify
- Use format: "GlossaryName.TermName"
- Use these glossary categories:
  * **Customer360.**: Customer, CustomerProfile, CustomerLifetimeValue, CustomerSegment, CustomerJourney, PurchaseHistory, CustomerPreferences, FirstPartyData, UnifiedProfile, CustomerID, Household
  * **Marketing.**: Campaign, PaidMedia, AdSpend, ROAS, CPA, CAC, Attribution, TouchPoint, Impression, Click, Conversion, ConversionRate, Channel, UTM, Audience, Retargeting, LookalikeAudience, CreativeAsset, AdSet, CampaignPerformance
  * **Loyalty.**: LoyaltyProgram, LoyaltyTier, LoyaltyPoints, PointsEarned, PointsRedeemed, Reward, Redemption, MemberStatus, LoyaltyMember, TierProgression
  * **Ecommerce.**: Order, OrderValue, AOV, GMV, Cart, Checkout, Abandonment, Product, SKU, Transaction
  * **Metrics.**: Revenue, Retention, Churn, RepeatPurchaseRate, NPS, CSAT, EngagementScore
- Suggest 3-7 glossary terms per table and 1-3 per relevant column
- Be comprehensive - it's better to suggest more terms that can be filtered

Common PII patterns to detect:
- Names: first_name, last_name, full_name, customer_name
- Contact: email, phone, address, zip_code, postal_code
- Identity: ssn, social_security, passport, driver_license, national_id
- Financial: credit_card, card_number, bank_account, routing_number
- Health: diagnosis, medical_record, health_condition (PHI)
- Authentication: password, secret, token, api_key (security sensitive)
"""

    def __init__(self, config: LLMConfig, logger: Optional[logging.Logger] = None):
        """
        Initialize the LLM enricher.
        
        Args:
            config: LLM configuration
            logger: Optional logger instance
        """
        if not ANTHROPIC_AVAILABLE:
            raise ImportError(
                "anthropic package is required for LLM enrichment. "
                "Install with: pip install anthropic"
            )
        
        self._config = config
        self._logger = logger or logging.getLogger(__name__)
        
        # Initialize Anthropic client
        self._client = anthropic.Anthropic(
            api_key=config.api_key,
            timeout=config.timeout
        )
        
        self._logger.info(f"LLMEnricher initialized with model: {config.model}")
    
    def _build_table_prompt(self, asset: DiscoveredAsset) -> str:
        """
        Build a prompt for table-level enrichment.
        
        Includes table name, schema context, and column information.
        """
        # Build column list if available
        column_info = ""
        if asset.columns:
            columns_list = []
            for col in asset.columns[:50]:  # Limit to 50 columns
                col_name = col.get('name', 'unknown')
                col_type = col.get('dataType', col.get('type', 'unknown'))
                col_desc = col.get('description', '')
                
                col_entry = f"  - {col_name} ({col_type})"
                if col_desc:
                    col_entry += f": {col_desc}"
                columns_list.append(col_entry)
            
            column_info = "\n".join(columns_list)
        
        # Build context section
        context_parts = []
        if asset.service:
            context_parts.append(f"Service: {asset.service}")
        if asset.database:
            context_parts.append(f"Database: {asset.database}")
        if asset.schema_name:
            context_parts.append(f"Schema: {asset.schema_name}")
        
        context_str = "\n".join(context_parts) if context_parts else "No additional context"
        
        # Organization context
        org_context = ""
        if self._config.organization_context:
            org_context = f"\nOrganization Context: {self._config.organization_context}"
        
        # Available tags for suggestion
        tags_context = ""
        if self._config.available_tags:
            tags_context = f"\nAvailable tags in the system: {', '.join(self._config.available_tags)}"
        
        # Available glossary terms
        glossary_context = ""
        if self._config.available_glossary_terms:
            glossary_context = f"\nAvailable glossary terms: {', '.join(self._config.available_glossary_terms)}"
        
        prompt = f"""Analyze this database table and provide metadata enrichment suggestions.

TABLE INFORMATION:
- Name: {asset.name}
- Fully Qualified Name: {asset.fullyQualifiedName}
- Type: {asset.asset_type.value}

CONTEXT:
{context_str}{org_context}{tags_context}{glossary_context}

COLUMNS:
{column_info if column_info else "No column information available"}

EXISTING DESCRIPTION:
{asset.description if asset.description else "None"}

**IMPORTANT: Business Glossary Terms are critical for data governance. Suggest comprehensive glossary terms!**

Examples of good glossary terms for RETAIL / CUSTOMER 360:
- For customer/profile tables: Customer360.Customer, Customer360.CustomerProfile, Customer360.CustomerLifetimeValue, Customer360.CustomerSegment, Customer360.CustomerJourney, Customer360.PurchaseHistory
- For marketing/campaign tables: Marketing.Campaign, Marketing.PaidMedia, Marketing.AdSpend, Marketing.ROAS, Marketing.CPA, Marketing.CAC, Marketing.Attribution, Marketing.Channel, Marketing.Impression, Marketing.Click, Marketing.Conversion
- For loyalty tables: Loyalty.LoyaltyProgram, Loyalty.LoyaltyTier, Loyalty.LoyaltyPoints, Loyalty.PointsEarned, Loyalty.PointsRedeemed, Loyalty.Reward, Loyalty.MemberStatus
- For order/transaction tables: Ecommerce.Order, Ecommerce.AOV, Ecommerce.GMV, Ecommerce.Cart, Ecommerce.Checkout, Ecommerce.Transaction
- For metrics columns: Metrics.Revenue, Metrics.Retention, Metrics.Churn, Metrics.RepeatPurchaseRate, Metrics.EngagementScore

Please provide enrichment suggestions in the following JSON format:
{{
    "table_description": "Clear 1-3 sentence description of what this table contains and its purpose",
    "data_domain": "Business domain (Customer360, Marketing, Loyalty, Ecommerce, Operations)",
    "data_tier": "Criticality tier (Tier1=critical/production, Tier2=important, Tier3=development/test)",
    "suggested_tags": ["Domain.Customer360", "Domain.Marketing", "Domain.Loyalty", "..."],
    "suggested_glossary_terms": ["Customer360.Term", "Marketing.Term", "Loyalty.Term", "..."],
    "confidence": 0.85,
    "columns": [
        {{
            "name": "column_name",
            "description": "What this column contains and represents",
            "sensitivity": "PII|PHI|PCI|Confidential|Internal|Public|null",
            "suggested_tags": ["Tag.Name"],
            "suggested_glossary_terms": ["Customer360.Term", "Marketing.Term"],
            "confidence": 0.9,
            "reasoning": "Brief explanation of sensitivity classification"
        }}
    ]
}}

IMPORTANT INSTRUCTIONS:
- Include descriptions for ALL columns listed above
- Be conservative with sensitivity labels - only apply when confident
- Use null for sensitivity if the column appears non-sensitive
- Confidence should be between 0.0 and 1.0
- **Suggest 5-10 glossary terms at the table level covering key business concepts**
- **Suggest 1-3 glossary terms for EACH column that represents a business entity, metric, or KPI**
- Use glossary prefixes: Customer360., Marketing., Loyalty., Ecommerce., Metrics.
- Focus on retail-specific terms: customer profiles, campaigns, ROAS, loyalty tiers, points, AOV, etc.
"""
        return prompt
    
    def _build_columns_only_prompt(self, asset: DiscoveredAsset) -> str:
        """Build a prompt focused only on column-level enrichment."""
        if not asset.columns:
            return ""
        
        columns_list = []
        for col in asset.columns[:100]:  # Limit columns
            col_name = col.get('name', 'unknown')
            col_type = col.get('dataType', col.get('type', 'unknown'))
            columns_list.append(f"- {col_name}: {col_type}")
        
        columns_str = "\n".join(columns_list)
        
        # Glossary context
        glossary_context = ""
        if self._config.available_glossary_terms:
            glossary_context = f"\nAvailable glossary terms: {', '.join(self._config.available_glossary_terms)}"
        
        prompt = f"""Analyze these database columns and provide descriptions, detect any that may contain sensitive data, and suggest business glossary terms.

This is a RETAIL CUSTOMER 360 dataset - focus on customer profiles, paid marketing, campaigns, and loyalty program concepts.

TABLE: {asset.fullyQualifiedName}
{glossary_context}

COLUMNS:
{columns_str}

For EACH column, provide a description, sensitivity classification, and relevant business glossary terms:
{{
    "columns": [
        {{
            "name": "column_name",
            "description": "Brief description of what this column contains and represents",
            "sensitivity": "PII|PHI|PCI|Confidential|Internal|Public|null",
            "pii_type": "email|phone|name|address|ssn|credit_card|null",
            "suggested_tags": ["PII.Email", "Domain.Customer360", "..."],
            "suggested_glossary_terms": ["Customer360.Term", "Marketing.Term", "Loyalty.Term", "..."],
            "confidence": 0.95,
            "reasoning": "Why this classification"
        }}
    ]
}}

IMPORTANT:
- Include an entry for EVERY column
- Use null for sensitivity if non-sensitive. Be conservative - only flag as sensitive if confident
- **Suggest 1-3 business glossary terms for EACH column using these categories:**
  * **Customer360.**: Customer, CustomerProfile, CustomerLifetimeValue, CustomerSegment, CustomerJourney, PurchaseHistory, CustomerPreferences, FirstPartyData, UnifiedProfile, CustomerID
  * **Marketing.**: Campaign, PaidMedia, AdSpend, ROAS, CPA, CAC, Attribution, TouchPoint, Impression, Click, Conversion, ConversionRate, Channel, UTM, Audience, Retargeting
  * **Loyalty.**: LoyaltyProgram, LoyaltyTier, LoyaltyPoints, PointsEarned, PointsRedeemed, Reward, Redemption, MemberStatus, TierProgression
  * **Ecommerce.**: Order, OrderValue, AOV, GMV, Cart, Checkout, Abandonment, Product, SKU, Transaction
  * **Metrics.**: Revenue, Retention, Churn, RepeatPurchaseRate, NPS, CSAT, EngagementScore
"""
        return prompt
    
    def _parse_llm_response(self, response_text: str) -> Dict[str, Any]:
        """
        Parse LLM response, extracting JSON from the text.
        
        Handles cases where the LLM includes markdown code blocks or extra text.
        """
        # Strip whitespace
        text = response_text.strip()
        
        # Remove markdown code blocks wrapper if present
        # Match opening fence: ```json or ``` followed by newline
        if text.startswith('```'):
            # Remove opening fence line
            lines = text.split('\n')
            lines = lines[1:]  # Skip first line (opening fence)
            text = '\n'.join(lines)
            
        # Remove closing fence
        text = text.strip()
        if text.endswith('```'):
            text = text[:-3].strip()
        
        # Try to parse the cleaned text
        try:
            result = json.loads(text)
            self._logger.debug(f"Successfully parsed JSON with {len(result.get('columns', []))} columns")
            return result
        except json.JSONDecodeError as e:
            self._logger.warning(f"JSON parse error at position {e.pos}: {e.msg}")
            self._logger.debug(f"Text around error: ...{text[max(0,e.pos-50):e.pos+50]}...")
        
        # Look for JSON object pattern in the text
        json_match = re.search(r'\{[\s\S]*\}', text)
        if json_match:
            try:
                result = json.loads(json_match.group(0))
                self._logger.debug(f"Regex parse succeeded with {len(result.get('columns', []))} columns")
                return result
            except json.JSONDecodeError as e:
                self._logger.warning(f"Regex JSON parse error: {e.msg} at pos {e.pos}")
        
        # Log the full response for debugging
        self._logger.error(f"Failed to parse LLM response. Full response length: {len(response_text)}")
        self._logger.debug(f"Response start: {response_text[:500]}")
        self._logger.debug(f"Response end: {response_text[-500:]}")
        return {}
    
    def _map_sensitivity(self, sensitivity_str: Optional[str]) -> Optional[SensitivityLevel]:
        """Map string sensitivity value to enum."""
        if not sensitivity_str or sensitivity_str.lower() == 'null':
            return None
        
        mapping = {
            'public': SensitivityLevel.PUBLIC,
            'internal': SensitivityLevel.INTERNAL,
            'confidential': SensitivityLevel.CONFIDENTIAL,
            'restricted': SensitivityLevel.RESTRICTED,
            'pii': SensitivityLevel.PII,
            'pii.sensitive': SensitivityLevel.PII_SENSITIVE,
            'phi': SensitivityLevel.PHI,
            'pci': SensitivityLevel.PCI,
        }
        
        return mapping.get(sensitivity_str.lower())
    
    def enrich_table(self, asset: DiscoveredAsset) -> TableEnrichment:
        """
        Generate LLM-powered enrichments for a table asset.
        
        This is the main method for enriching tables. It:
        1. Builds a contextual prompt with table/column info
        2. Calls Claude to analyze the asset
        3. Parses the response into structured enrichments
        
        Args:
            asset: The discovered asset to enrich
            
        Returns:
            TableEnrichment with suggested metadata
            
        Example:
            enrichment = llm_enricher.enrich_table(table_asset)
            print(f"Suggested description: {enrichment.description}")
            for col in enrichment.column_enrichments:
                if col.sensitivity:
                    print(f"Column {col.column_name} is {col.sensitivity.value}")
        """
        prompt = self._build_table_prompt(asset)
        
        try:
            # Call Claude API
            message = self._client.messages.create(
                model=self._config.model,
                max_tokens=self._config.max_tokens,
                temperature=self._config.temperature,
                system=self.SYSTEM_PROMPT,
                messages=[
                    {"role": "user", "content": prompt}
                ]
            )
            
            # Extract response text
            response_text = message.content[0].text
            tokens_used = message.usage.input_tokens + message.usage.output_tokens
            
            # Parse JSON response
            parsed = self._parse_llm_response(response_text)
            
            if not parsed:
                self._logger.warning(f"Empty parsed response for {asset.fullyQualifiedName}")
                return TableEnrichment(
                    asset_fqn=asset.fullyQualifiedName,
                    asset_type=asset.asset_type.value,
                    model_used=self._config.model,
                    tokens_used=tokens_used
                )
            
            # Build column enrichments
            column_enrichments = []
            for col_data in parsed.get('columns', []):
                col_enrichment = ColumnEnrichment(
                    column_name=col_data.get('name', ''),
                    description=col_data.get('description'),
                    sensitivity=self._map_sensitivity(col_data.get('sensitivity')),
                    suggested_tags=col_data.get('suggested_tags', []),
                    suggested_glossary_terms=col_data.get('suggested_glossary_terms', []),
                    data_classification=col_data.get('pii_type'),
                    confidence=col_data.get('confidence', 0.0),
                    reasoning=col_data.get('reasoning')
                )
                column_enrichments.append(col_enrichment)
            
            # Build table enrichment
            enrichment = TableEnrichment(
                asset_fqn=asset.fullyQualifiedName,
                asset_type=asset.asset_type.value,
                description=parsed.get('table_description'),
                suggested_tags=parsed.get('suggested_tags', []),
                suggested_glossary_terms=parsed.get('suggested_glossary_terms', []),
                data_domain=parsed.get('data_domain'),
                data_tier=parsed.get('data_tier'),
                column_enrichments=column_enrichments,
                confidence=parsed.get('confidence', 0.0),
                model_used=self._config.model,
                tokens_used=tokens_used
            )
            
            self._logger.info(
                f"Generated enrichment for {asset.fullyQualifiedName}: "
                f"{len(column_enrichments)} columns, confidence={enrichment.confidence}"
            )
            
            return enrichment
            
        except anthropic.APIError as e:
            self._logger.error(f"Anthropic API error for {asset.fullyQualifiedName}: {e}")
            raise
        except Exception as e:
            self._logger.error(f"Error enriching {asset.fullyQualifiedName}: {e}")
            raise
    
    def enrich_columns(self, asset: DiscoveredAsset) -> List[ColumnEnrichment]:
        """
        Generate LLM-powered enrichments for just the columns of an asset.
        
        More efficient than enrich_table when you only need column metadata.
        
        Args:
            asset: The discovered asset with columns to enrich
            
        Returns:
            List of ColumnEnrichment for each analyzed column
        """
        if not asset.columns:
            return []
        
        prompt = self._build_columns_only_prompt(asset)
        
        try:
            message = self._client.messages.create(
                model=self._config.model,
                max_tokens=self._config.max_tokens,
                temperature=self._config.temperature,
                system=self.SYSTEM_PROMPT,
                messages=[
                    {"role": "user", "content": prompt}
                ]
            )
            
            response_text = message.content[0].text
            parsed = self._parse_llm_response(response_text)
            
            enrichments = []
            for col_data in parsed.get('columns', []):
                enrichment = ColumnEnrichment(
                    column_name=col_data.get('name', ''),
                    description=col_data.get('description'),
                    sensitivity=self._map_sensitivity(col_data.get('sensitivity')),
                    suggested_tags=col_data.get('suggested_tags', []),
                    suggested_glossary_terms=col_data.get('suggested_glossary_terms', []),
                    data_classification=col_data.get('pii_type'),
                    confidence=col_data.get('confidence', 0.0),
                    reasoning=col_data.get('reasoning')
                )
                enrichments.append(enrichment)
            
            return enrichments
            
        except Exception as e:
            self._logger.error(f"Error enriching columns for {asset.fullyQualifiedName}: {e}")
            raise
    
    def detect_pii_columns(self, asset: DiscoveredAsset) -> List[ColumnEnrichment]:
        """
        Specifically detect PII/sensitive columns in an asset.
        
        Returns only columns that appear to contain sensitive data.
        
        Args:
            asset: The discovered asset to analyze
            
        Returns:
            List of ColumnEnrichment for sensitive columns only
        """
        all_columns = self.enrich_columns(asset)
        
        # Filter to only sensitive columns
        sensitive = [
            col for col in all_columns
            if col.sensitivity is not None and col.confidence >= 0.7
        ]
        
        return sensitive
    
    def batch_enrich_tables(
        self,
        assets: List[DiscoveredAsset],
        skip_existing_descriptions: bool = True
    ) -> List[TableEnrichment]:
        """
        Enrich multiple tables in batch.
        
        Processes tables one at a time (to respect rate limits) but
        collects all results.
        
        Args:
            assets: List of assets to enrich
            skip_existing_descriptions: Skip assets that already have descriptions
            
        Returns:
            List of TableEnrichment for each processed asset
        """
        import time
        
        results = []
        
        for i, asset in enumerate(assets):
            # Skip if already has description and configured to skip
            if skip_existing_descriptions and asset.has_description():
                self._logger.info(f"Skipping {asset.fullyQualifiedName} - already has description")
                continue
            
            try:
                enrichment = self.enrich_table(asset)
                results.append(enrichment)
                
                # Rate limiting - simple delay between requests
                if i < len(assets) - 1:
                    delay = 60.0 / self._config.max_requests_per_minute
                    time.sleep(delay)
                    
            except Exception as e:
                self._logger.error(f"Failed to enrich {asset.fullyQualifiedName}: {e}")
                # Continue with next asset
                continue
        
        return results
    
    def suggest_tags_for_asset(self, asset: DiscoveredAsset) -> List[str]:
        """
        Get just tag suggestions for an asset (lighter weight than full enrichment).
        
        Returns:
            List of suggested tag FQNs
        """
        prompt = f"""Based on this data asset, suggest appropriate classification tags.

Asset: {asset.fullyQualifiedName}
Type: {asset.asset_type.value}
Current Description: {asset.description or 'None'}

Available tags: {', '.join(self._config.available_tags) if self._config.available_tags else 'Any appropriate tags'}

Respond with JSON:
{{"tags": ["Tag.Name", "Tag.Name2"]}}
"""
        
        try:
            message = self._client.messages.create(
                model=self._config.model,
                max_tokens=500,
                temperature=0.2,
                messages=[{"role": "user", "content": prompt}]
            )
            
            parsed = self._parse_llm_response(message.content[0].text)
            return parsed.get('tags', [])
            
        except Exception as e:
            self._logger.error(f"Error suggesting tags for {asset.fullyQualifiedName}: {e}")
            return []


def create_llm_enricher(config: Optional[LLMConfig] = None) -> LLMEnricher:
    """
    Factory function to create an LLMEnricher.
    
    Args:
        config: Optional LLMConfig. If not provided, loads from environment.
        
    Returns:
        Configured LLMEnricher instance
    """
    if config is None:
        config = LLMConfig.from_env()
    return LLMEnricher(config)
