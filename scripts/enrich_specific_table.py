#!/usr/bin/env python3
"""
Enrich a Specific Table with LLM-Generated Metadata
====================================================

This script enriches a single table in OpenMetadata using AI-powered
metadata generation from Anthropic's Claude.

Usage:
    # Set environment variables first (or use .env file)
    export ANTHROPIC_API_KEY=sk-ant-...
    
    # Run with default settings (edit TABLE_CONFIG below)
    python -m src.enrich_specific_table
    
    # Or run directly
    python src/enrich_specific_table.py

Configuration:
    Edit the TABLE_CONFIG section below, or pass environment variables:
    - ENRICH_SERVICE: Service name in OpenMetadata
    - ENRICH_DATABASE: Database name
    - ENRICH_SCHEMA: Schema name
    - ENRICH_TABLE: Table name
"""

import os
import sys
from pathlib import Path

# Add parent to path if running directly
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import AgentConfig
from src.logging_module import initialize_logger
from src.http_client import create_client
from src.discovery import AssetDiscovery, AssetType
from src.enrichment import MetadataEnricher

# Try to import LLM module (optional)
try:
    from src.llm_enrichment import LLMEnricher, LLMConfig
    LLM_AVAILABLE = True
except ImportError:
    LLM_AVAILABLE = False


# ============================================================================
# TABLE CONFIGURATION - Edit these values for your target table
# ============================================================================
TABLE_CONFIG = {
    # The service name as shown in OpenMetadata (e.g., "snowflake_prod", "bigquery_dev")
    "service": os.getenv("ENRICH_SERVICE", "Redshift-Dev-Connection"),
    
    # Database name
    "database": os.getenv("ENRICH_DATABASE", "dev"),
    
    # Schema name
    "schema": os.getenv("ENRICH_SCHEMA", "gold"),
    
    # Table name
    "table": os.getenv("ENRICH_TABLE", "gold_marketing_customers"),
}

# ============================================================================
# ENRICHMENT OPTIONS - Customize what gets enriched
# ============================================================================
ENRICHMENT_OPTIONS = {
    # Use LLM to generate descriptions and detect PII
    "use_llm": True,
    
    # Apply the generated enrichments to OpenMetadata
    # Set to False to just preview what would be applied
    "apply_enrichments": True,
    
    # Overwrite existing description if one exists
    "overwrite_description": True,
    
    # Manual enrichments (applied if use_llm is False or as additions)
    "manual_description": None,  # Set to a string to use manual description
    "manual_tags": [],           # e.g., ["PII.Sensitive", "Tier.Tier1"]
    "manual_owner": None,        # e.g., {"fqn": "data_engineering", "type": "team"}
}


def build_fqn(config: dict) -> str:
    """Build Fully Qualified Name from config."""
    return f"{config['service']}.{config['database']}.{config['schema']}.{config['table']}"


def print_table_info(table):
    """Print information about the discovered table."""
    print("\n" + "=" * 60)
    print("TABLE INFORMATION")
    print("=" * 60)
    print(f"  Name: {table.name}")
    print(f"  FQN:  {table.fullyQualifiedName}")
    print(f"  ID:   {table.id}")
    
    if table.description:
        print(f"\n  Current Description:")
        print(f"    {table.description[:200]}{'...' if len(table.description) > 200 else ''}")
    else:
        print(f"\n  Description: None (will be enriched)")
    
    if table.owner:
        print(f"\n  Current Owner: {table.owner.name} ({table.owner.type})")
    else:
        print(f"\n  Owner: None")
    
    if table.tags:
        print(f"\n  Current Tags:")
        for tag in table.tags:
            print(f"    - {tag.tagFQN}")
    else:
        print(f"\n  Tags: None")
    
    if table.columns:
        print(f"\n  Columns: {len(table.columns)}")
        for col in table.columns[:10]:  # Show first 10
            col_name = col.get('name', 'unknown')
            col_type = col.get('dataType', col.get('type', '?'))
            print(f"    - {col_name} ({col_type})")
        if len(table.columns) > 10:
            print(f"    ... and {len(table.columns) - 10} more")
    
    print("=" * 60)


def print_llm_enrichments(enrichment):
    """Print LLM-generated enrichment suggestions."""
    print("\n" + "=" * 60)
    print("AI-GENERATED ENRICHMENTS")
    print("=" * 60)
    
    print(f"\n📝 Suggested Description:")
    print(f"   {enrichment.description or 'None generated'}")
    
    print(f"\n🏢 Data Domain: {enrichment.data_domain or 'Unknown'}")
    print(f"⭐ Data Tier: {enrichment.data_tier or 'Unknown'}")
    print(f"🎯 Confidence: {enrichment.confidence:.0%}")
    
    if enrichment.suggested_tags:
        print(f"\n🏷️  Suggested Tags:")
        for tag in enrichment.suggested_tags:
            print(f"   - {tag}")
    
    if enrichment.suggested_glossary_terms:
        print(f"\n📚 Suggested Glossary Terms:")
        for term in enrichment.suggested_glossary_terms:
            print(f"   - {term}")
    
    # Show all column enrichments
    if enrichment.column_enrichments:
        print(f"\n📋 Column Enrichments ({len(enrichment.column_enrichments)} columns):")
        for col in enrichment.column_enrichments:
            print(f"\n   🔷 {col.column_name}")
            if col.description:
                desc_preview = col.description[:80] + "..." if len(col.description) > 80 else col.description
                print(f"      Description: {desc_preview}")
            if col.sensitivity:
                print(f"      ⚠️  Sensitivity: {col.sensitivity.value} ({col.confidence:.0%})")
                if col.reasoning:
                    print(f"      Reason: {col.reasoning}")
            if col.suggested_tags:
                print(f"      Tags: {', '.join(col.suggested_tags)}")
            if col.suggested_glossary_terms:
                print(f"      📚 Glossary: {', '.join(col.suggested_glossary_terms)}")
            if col.data_classification:
                print(f"      PII Type: {col.data_classification}")
    else:
        print(f"\n📋 No column enrichments generated")
    
    print(f"\n📊 Tokens used: {enrichment.tokens_used}")
    print("=" * 60)


def apply_enrichments(table, enricher, enrichment=None, options=None):
    """Apply enrichments to the table with auto-provisioning of tags and glossary terms."""
    options = options or ENRICHMENT_OPTIONS
    results = []
    
    print("\n" + "=" * 60)
    print("APPLYING ENRICHMENTS (with auto-provisioning)")
    print("=" * 60)
    
    # Determine description to use
    description = options.get("manual_description")
    if not description and enrichment:
        description = enrichment.description
    
    # Apply description
    if description:
        if table.has_description() and not options.get("overwrite_description"):
            print(f"\n📝 Description: ⏭️  Skipped (already exists)")
        else:
            result = enricher.add_description(
                table, 
                description, 
                overwrite=options.get("overwrite_description", False)
            )
            status = "✅ Added" if result.success else f"❌ Failed: {result.error}"
            print(f"\n📝 Description: {status}")
            results.append(result)
    
    # Determine tags to apply
    tags = list(options.get("manual_tags", []))
    if enrichment and enrichment.suggested_tags:
        tags.extend(enrichment.suggested_tags)
    tags = list(set(tags))  # Deduplicate
    
    # Apply tags with auto-provisioning
    if tags:
        print(f"\n🏷️  Tags (auto-provision enabled):")
        for tag in tags:
            # Use auto-provisioning method - will create tag if it doesn't exist
            result = enricher.add_tag_with_auto_provision(
                table, 
                tag,
                tag_description=f"Auto-created tag for {tag}"
            )
            if result.skipped:
                status = "⏭️  Already exists"
            elif result.success:
                status = "✅ Added"
            else:
                status = f"❌ Failed: {result.error}"
            print(f"   {tag}: {status}")
            results.append(result)
    
    # Apply glossary terms from LLM suggestions with auto-provisioning
    if enrichment and enrichment.suggested_glossary_terms:
        print(f"\n📚 Glossary Terms (auto-provision enabled):")
        for term_fqn in enrichment.suggested_glossary_terms:
            result = enricher.add_glossary_term_with_auto_provision(
                table,
                term_fqn,
                term_description=f"Auto-created glossary term for {term_fqn}"
            )
            if result.skipped:
                status = "⏭️  Already linked"
            elif result.success:
                status = "✅ Linked"
            else:
                status = f"❌ Failed: {result.error}"
            print(f"   {term_fqn}: {status}")
            results.append(result)
    
    # Apply owner
    owner_config = options.get("manual_owner")
    if owner_config:
        result = enricher.set_owner(
            table,
            owner_config.get("fqn", ""),
            owner_type=owner_config.get("type", "team"),
            overwrite=False
        )
        if result.skipped:
            status = "⏭️  Already has owner"
        elif result.success:
            status = "✅ Set"
        else:
            status = f"❌ Failed: {result.error}"
        print(f"\n👤 Owner ({owner_config.get('fqn')}): {status}")
        results.append(result)
    
    # Apply column enrichments from LLM with auto-provisioning
    if enrichment and enrichment.column_enrichments:
        print(f"\n📋 Column Enrichments ({len(enrichment.column_enrichments)} columns, auto-provision enabled):")
        for col_enrich in enrichment.column_enrichments:
            col_name = col_enrich.column_name
            
            # Apply column description if generated
            if col_enrich.description:
                result = enricher.add_column_description(
                    table,
                    col_name,
                    col_enrich.description,
                    overwrite=options.get("overwrite_description", False)
                )
                if result.skipped:
                    status = "⏭️  Exists"
                elif result.success:
                    status = "✅ Added"
                else:
                    status = f"❌ {result.error}"
                print(f"   📝 {col_name}: {status}")
                results.append(result)
            
            # Collect all tags to apply (from suggested_tags + sensitivity)
            all_tags = list(col_enrich.suggested_tags) if col_enrich.suggested_tags else []
            
            # Convert sensitivity level to tag if present
            if col_enrich.sensitivity:
                sensitivity_tag = col_enrich.sensitivity.value
                # Map sensitivity to standard tag format if needed
                if sensitivity_tag and sensitivity_tag not in all_tags:
                    # Add sensitivity as a tag (e.g., "PII.Sensitive", "PHI", "PCI", "Confidential")
                    all_tags.append(sensitivity_tag)
            
            # Apply column tags with auto-provisioning
            if all_tags:
                for tag in all_tags:
                    # Use auto-provisioning method - will create tag if it doesn't exist
                    result = enricher.add_column_tag_with_auto_provision(
                        table, 
                        col_name, 
                        tag,
                        tag_description=f"Auto-created tag: {tag}"
                    )
                    if result.skipped:
                        print(f"   🏷️  {col_name} [{tag}]: ⏭️  Exists")
                    elif result.success:
                        print(f"   🏷️  {col_name} [{tag}]: ✅ Added")
                    else:
                        print(f"   🏷️  {col_name} [{tag}]: ❌ {result.error}")
                    results.append(result)
            
            # Apply glossary terms for this column (if any)
            col_glossary_terms = col_enrich.suggested_glossary_terms if hasattr(col_enrich, 'suggested_glossary_terms') and col_enrich.suggested_glossary_terms else []
            for term_fqn in col_glossary_terms:
                result = enricher.add_glossary_term_with_auto_provision(
                    table,
                    term_fqn,
                    term_description=f"Auto-created term for column {col_name}: {term_fqn}"
                )
                if result.skipped:
                    print(f"   📚 {col_name} [{term_fqn}]: ⏭️  Exists")
                elif result.success:
                    print(f"   📚 {col_name} [{term_fqn}]: ✅ Linked")
                else:
                    print(f"   📚 {col_name} [{term_fqn}]: ❌ {result.error}")
                results.append(result)

    print("\n" + "=" * 60)
    
    # Summary
    successful = sum(1 for r in results if r.success and not r.skipped)
    skipped = sum(1 for r in results if r.skipped)
    failed = sum(1 for r in results if not r.success and not r.skipped)
    
    print(f"\n📊 Summary: {successful} applied, {skipped} skipped, {failed} failed")
    
    return results


def main():
    """Main entry point for table enrichment."""
    
    # Build FQN
    table_fqn = build_fqn(TABLE_CONFIG)
    
    print("\n" + "=" * 60)
    print("OPENMETADATA TABLE ENRICHMENT")
    print("=" * 60)
    print(f"\n🎯 Target Table: {table_fqn}")
    print(f"🤖 LLM Enabled: {ENRICHMENT_OPTIONS['use_llm'] and LLM_AVAILABLE}")
    print(f"⚡ Apply Changes: {ENRICHMENT_OPTIONS['apply_enrichments']}")
    
    # Validate configuration
    if TABLE_CONFIG["service"] == "your_service_name":
        print("\n⚠️  WARNING: Using default service name!")
        print("   Edit TABLE_CONFIG in this file or set ENRICH_SERVICE env var")
        print("\n   Example:")
        print("     export ENRICH_SERVICE=snowflake_prod")
        print("     export ENRICH_DATABASE=dev")
        print("     export ENRICH_SCHEMA=gold")
        print("     export ENRICH_TABLE=gold_marketing_customers")
    
    # Load configuration
    try:
        config = AgentConfig.load_from_env()
    except ValueError as e:
        print(f"\n❌ Configuration error: {e}")
        print("   Make sure you have a .env file with required settings")
        print("   See .env.example for template")
        return 1
    
    # Initialize services
    logger = initialize_logger(config.logging)
    client = create_client(config, logger)
    discovery = AssetDiscovery(client, config, logger)
    enricher = MetadataEnricher(client, config, logger)
    
    # Initialize LLM if enabled
    llm_enricher = None
    if ENRICHMENT_OPTIONS["use_llm"] and LLM_AVAILABLE:
        try:
            llm_config = LLMConfig.from_env()
            llm_enricher = LLMEnricher(llm_config, logger._logger)
            print(f"🤖 LLM Model: {llm_config.model}")
        except ValueError as e:
            print(f"\n⚠️  LLM not available: {e}")
            print("   Continuing without LLM enrichment...")
    
    # Fetch the table
    print(f"\n🔍 Fetching table from OpenMetadata...")
    
    try:
        table = discovery.get_asset_by_fqn(
            AssetType.TABLES,
            table_fqn,
            fields=["columns", "tags", "owners", "description"]
        )
    except Exception as e:
        print(f"\n❌ Error fetching table: {e}")
        client.close()
        return 1
    
    if not table:
        print(f"\n❌ Table not found: {table_fqn}")
        print("\n💡 Troubleshooting tips:")
        print("   1. Check the service name in OpenMetadata UI")
        print("   2. Verify the database and schema names")
        print("   3. Use the search API to find the correct FQN:")
        print(f"      GET /api/v1/search/query?q={TABLE_CONFIG['table']}")
        client.close()
        return 1
    
    # Print table information
    print_table_info(table)
    
    # Generate LLM enrichments if enabled
    enrichment = None
    if llm_enricher:
        print("\n🤖 Generating AI enrichments...")
        try:
            enrichment = llm_enricher.enrich_table(table)
            print_llm_enrichments(enrichment)
        except Exception as e:
            print(f"\n⚠️  LLM enrichment failed: {e}")
            print("   Continuing with manual enrichments only...")
    
    # Apply enrichments if enabled
    if ENRICHMENT_OPTIONS["apply_enrichments"]:
        apply_enrichments(table, enricher, enrichment, ENRICHMENT_OPTIONS)
    else:
        print("\n⏸️  Dry run mode - no changes applied")
        print("   Set ENRICHMENT_OPTIONS['apply_enrichments'] = True to apply")
    
    # Cleanup
    client.close()
    print("\n✅ Done!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
