#!/usr/bin/env python3
"""
Example: LLM-Powered Metadata Enrichment
=========================================

This example demonstrates how to use Anthropic's Claude to automatically
generate rich metadata for OpenMetadata assets including:

- Table and column descriptions
- PII/sensitivity detection  
- Tag suggestions
- Glossary term recommendations

Prerequisites:
    pip install anthropic
    export ANTHROPIC_API_KEY=sk-ant-...

Usage:
    python examples/llm_enrichment_example.py
"""

import os
import sys
from pathlib import Path

# Add src to path for development
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import AgentConfig
from src.http_client import create_client
from src.discovery import AssetDiscovery, AssetType, DiscoveredAsset
from src.enrichment import MetadataEnricher
from src.llm_enrichment import LLMEnricher, LLMConfig, TableEnrichment
from src.logging_module import initialize_logger


def print_enrichment_summary(enrichment: TableEnrichment):
    """Pretty print the LLM-generated enrichments."""
    print("\n" + "=" * 60)
    print(f"ENRICHMENT RESULTS: {enrichment.asset_fqn}")
    print("=" * 60)
    
    print(f"\n📝 Generated Description:")
    print(f"   {enrichment.description or 'None'}")
    
    print(f"\n🏷️  Suggested Tags: {enrichment.suggested_tags}")
    print(f"📚 Suggested Glossary Terms: {enrichment.suggested_glossary_terms}")
    print(f"🏢 Data Domain: {enrichment.data_domain}")
    print(f"⭐ Data Tier: {enrichment.data_tier}")
    print(f"🎯 Confidence: {enrichment.confidence:.0%}")
    
    if enrichment.column_enrichments:
        print(f"\n📊 Column Analysis ({len(enrichment.column_enrichments)} columns):")
        print("-" * 50)
        
        for col in enrichment.column_enrichments:
            sensitivity_emoji = "🔴" if col.sensitivity else "🟢"
            print(f"\n   {sensitivity_emoji} {col.column_name}")
            if col.description:
                print(f"      Description: {col.description}")
            if col.sensitivity:
                print(f"      ⚠️  Sensitivity: {col.sensitivity.value}")
                print(f"      Reasoning: {col.reasoning}")
            if col.suggested_tags:
                print(f"      Tags: {col.suggested_tags}")
            print(f"      Confidence: {col.confidence:.0%}")
    
    print(f"\n📈 Tokens used: {enrichment.tokens_used}")
    print("=" * 60)


def example_enrich_single_table():
    """
    Example: Enrich a single table with LLM.
    
    This shows the basic flow of using LLM to generate metadata.
    """
    print("\n🚀 Example 1: Enrich a Single Table\n")
    
    # Load configurations
    config = AgentConfig.load_from_env()
    llm_config = LLMConfig.from_env()
    
    # Initialize services
    logger = initialize_logger(config.logging)
    client = create_client(config, logger)
    discovery = AssetDiscovery(client, config, logger)
    llm_enricher = LLMEnricher(llm_config)
    
    # Fetch a table
    # Replace with an actual table FQN from your OpenMetadata
    table_fqn = "sample_data.ecommerce_db.customers"
    
    print(f"📥 Fetching table: {table_fqn}")
    table = discovery.get_asset_by_fqn(
        AssetType.TABLES, 
        table_fqn,
        fields=["columns", "owner", "tags"]
    )
    
    if not table:
        print(f"❌ Table not found: {table_fqn}")
        # Create a mock table for demonstration
        print("📝 Using mock data for demonstration...")
        table = DiscoveredAsset(
            id="mock-uuid",
            name="customers",
            fullyQualifiedName="sample_data.ecommerce_db.customers",
            asset_type=AssetType.TABLES,
            service="sample_data",
            database="ecommerce_db",
            columns=[
                {"name": "customer_id", "dataType": "BIGINT"},
                {"name": "first_name", "dataType": "VARCHAR"},
                {"name": "last_name", "dataType": "VARCHAR"},
                {"name": "email", "dataType": "VARCHAR"},
                {"name": "phone_number", "dataType": "VARCHAR"},
                {"name": "billing_address", "dataType": "VARCHAR"},
                {"name": "credit_card_number", "dataType": "VARCHAR"},
                {"name": "ssn", "dataType": "VARCHAR"},
                {"name": "date_of_birth", "dataType": "DATE"},
                {"name": "created_at", "dataType": "TIMESTAMP"},
                {"name": "loyalty_points", "dataType": "INTEGER"},
            ]
        )
    
    # Generate LLM enrichment
    print("🤖 Calling Claude for enrichment analysis...")
    enrichment = llm_enricher.enrich_table(table)
    
    # Display results
    print_enrichment_summary(enrichment)
    
    client.close()
    return enrichment


def example_detect_pii():
    """
    Example: Detect PII columns across tables.
    
    Useful for data governance and compliance scanning.
    """
    print("\n🔍 Example 2: PII Detection Scan\n")
    
    llm_config = LLMConfig.from_env()
    llm_enricher = LLMEnricher(llm_config)
    
    # Mock tables for demonstration
    tables = [
        DiscoveredAsset(
            id="1", name="users", fullyQualifiedName="db.users",
            asset_type=AssetType.TABLES,
            columns=[
                {"name": "user_id", "dataType": "INT"},
                {"name": "username", "dataType": "VARCHAR"},
                {"name": "email_address", "dataType": "VARCHAR"},
                {"name": "password_hash", "dataType": "VARCHAR"},
                {"name": "social_security_number", "dataType": "VARCHAR"},
            ]
        ),
        DiscoveredAsset(
            id="2", name="transactions", fullyQualifiedName="db.transactions",
            asset_type=AssetType.TABLES,
            columns=[
                {"name": "txn_id", "dataType": "INT"},
                {"name": "amount", "dataType": "DECIMAL"},
                {"name": "card_number", "dataType": "VARCHAR"},
                {"name": "cvv", "dataType": "VARCHAR"},
            ]
        ),
    ]
    
    print("🔎 Scanning tables for PII...")
    
    for table in tables:
        print(f"\n📋 Analyzing: {table.fullyQualifiedName}")
        
        pii_columns = llm_enricher.detect_pii_columns(table)
        
        if pii_columns:
            print(f"   ⚠️  Found {len(pii_columns)} sensitive columns:")
            for col in pii_columns:
                print(f"      🔴 {col.column_name}: {col.sensitivity.value if col.sensitivity else 'Unknown'}")
                print(f"         Confidence: {col.confidence:.0%}")
                print(f"         Reason: {col.reasoning}")
        else:
            print("   ✅ No PII detected")


def example_apply_llm_enrichments():
    """
    Example: Generate LLM enrichments and apply them to OpenMetadata.
    
    This shows the full workflow: LLM generates suggestions, then
    we apply them via the OM API.
    """
    print("\n⚡ Example 3: Generate and Apply Enrichments\n")
    
    # Load configurations
    config = AgentConfig.load_from_env()
    llm_config = LLMConfig.from_env()
    
    # Initialize services
    logger = initialize_logger(config.logging)
    client = create_client(config, logger)
    discovery = AssetDiscovery(client, config, logger)
    om_enricher = MetadataEnricher(client, config, logger)
    llm_enricher = LLMEnricher(llm_config)
    
    # Get tables that need enrichment (no description)
    print("📥 Finding tables without descriptions...")
    
    tables_to_enrich = []
    for table in discovery.discover_assets(AssetType.TABLES, fields=["columns", "tags"]):
        if not table.has_description():
            tables_to_enrich.append(table)
            if len(tables_to_enrich) >= 5:  # Limit for demo
                break
    
    print(f"📊 Found {len(tables_to_enrich)} tables to enrich")
    
    for table in tables_to_enrich:
        print(f"\n🔄 Processing: {table.fullyQualifiedName}")
        
        # Step 1: Generate LLM enrichments
        print("   🤖 Generating AI suggestions...")
        enrichment = llm_enricher.enrich_table(table)
        
        # Step 2: Apply enrichments (only high-confidence ones)
        if enrichment.confidence >= 0.7:
            
            # Apply description
            if enrichment.description:
                print(f"   ✏️  Adding description...")
                result = om_enricher.add_description(table, enrichment.description)
                print(f"      {'✅' if result.success else '❌'} Description: {result.success}")
            
            # Apply tags
            for tag in enrichment.suggested_tags:
                print(f"   🏷️  Adding tag: {tag}...")
                result = om_enricher.add_tag(table, tag)
                print(f"      {'✅' if result.success else '❌'} Tag {tag}: {result.success}")
            
            # Log sensitive columns found
            sensitive_cols = [c for c in enrichment.column_enrichments if c.sensitivity]
            if sensitive_cols:
                print(f"   ⚠️  Found {len(sensitive_cols)} potentially sensitive columns:")
                for col in sensitive_cols:
                    print(f"      - {col.column_name}: {col.sensitivity.value}")
        else:
            print(f"   ⏭️  Skipping - confidence too low ({enrichment.confidence:.0%})")
    
    client.close()
    print("\n✅ Enrichment complete!")


def example_custom_enrichment_rule():
    """
    Example: Create a custom enrichment rule that uses LLM.
    
    This shows how to integrate LLM enrichment into the agent's
    rule-based system.
    """
    print("\n🔧 Example 4: Custom LLM Enrichment Rule\n")
    
    from src.agent import EnrichmentAgent
    
    # Initialize LLM enricher (will be used by the rule)
    llm_config = LLMConfig.from_env()
    llm_enricher_instance = LLMEnricher(llm_config)
    
    def llm_description_rule(asset: DiscoveredAsset, om_enricher: MetadataEnricher):
        """
        Custom rule that uses LLM to generate descriptions.
        Only applies to assets without descriptions.
        """
        from src.enrichment import EnrichmentResult
        
        results = []
        
        # Skip if already has description
        if asset.has_description():
            return results
        
        # Skip non-tables for this example
        if asset.asset_type != AssetType.TABLES:
            return results
        
        try:
            # Generate LLM enrichment
            enrichment = llm_enricher_instance.enrich_table(asset)
            
            # Apply description if confident
            if enrichment.description and enrichment.confidence >= 0.7:
                result = om_enricher.add_description(
                    asset, 
                    enrichment.description,
                    overwrite=False
                )
                results.append(result)
            
            # Apply suggested tags
            for tag in enrichment.suggested_tags:
                result = om_enricher.add_tag(asset, tag)
                results.append(result)
                
        except Exception as e:
            print(f"LLM enrichment failed for {asset.fullyQualifiedName}: {e}")
        
        return results
    
    # Create agent and add the LLM rule
    config = AgentConfig.load_from_env()
    
    with EnrichmentAgent(config) as agent:
        # Add our custom LLM rule
        agent.add_enrichment_rule(llm_description_rule)
        
        # Run the agent (it will apply our rule to discovered assets)
        print("🚀 Running agent with LLM enrichment rule...")
        summary = agent.run(max_assets=3)  # Limit for demo
        
        print(f"\n📊 Summary:")
        print(f"   Assets processed: {summary.assets_processed}")
        print(f"   Descriptions added: {summary.descriptions_added}")
        print(f"   Tags added: {summary.tags_added}")


if __name__ == "__main__":
    # Check for API key
    if not os.getenv('ANTHROPIC_API_KEY'):
        print("❌ Error: ANTHROPIC_API_KEY environment variable is required")
        print("   Set it with: export ANTHROPIC_API_KEY=sk-ant-...")
        sys.exit(1)
    
    print("=" * 60)
    print("🤖 LLM-Powered Metadata Enrichment Examples")
    print("=" * 60)
    
    # Run examples
    try:
        # Example 1: Basic single table enrichment
        example_enrich_single_table()
        
        # Example 2: PII detection
        # Uncomment to run:
        # example_detect_pii()
        
        # Example 3: Full workflow (requires OM connection)
        # Uncomment to run:
        # example_apply_llm_enrichments()
        
        # Example 4: Custom rule integration
        # Uncomment to run:
        # example_custom_enrichment_rule()
        
    except KeyboardInterrupt:
        print("\n\n⚠️ Interrupted by user")
    except Exception as e:
        print(f"\n❌ Error: {e}")
        raise
