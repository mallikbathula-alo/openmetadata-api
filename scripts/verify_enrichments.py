#!/usr/bin/env python3
"""
Verify Enrichments Applied to OpenMetadata Assets
==================================================

This script verifies that enrichments (descriptions, tags, etc.) have been
successfully applied to tables in OpenMetadata.

Usage:
    # Verify a specific table
    python src/verify_enrichments.py
    
    # Or with environment variables
    VERIFY_TABLE_FQN="service.database.schema.table" python src/verify_enrichments.py

Configuration:
    Edit TABLE_FQN below or set via environment variable VERIFY_TABLE_FQN
"""

import os
import sys
from pathlib import Path

# Add parent to path if running directly
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
load_dotenv()

from src.config import AgentConfig
from src.http_client import create_client
from src.discovery import AssetDiscovery, AssetType


# ============================================================================
# CONFIGURATION
# ============================================================================
TABLE_FQN = os.getenv(
    "VERIFY_TABLE_FQN",
    "Redshift-Dev-Connection.dev.gold.gold_marketing_customers"
)


def print_header(title: str):
    """Print a formatted header."""
    print("\n" + "=" * 70)
    print(f"  {title}")
    print("=" * 70)


def verify_table_enrichments(table_fqn: str) -> dict:
    """
    Verify enrichments applied to a table.
    
    Args:
        table_fqn: Fully qualified name of the table
        
    Returns:
        Dictionary with verification results
    """
    # Initialize
    config = AgentConfig.load_from_env()
    client = create_client(config)
    discovery = AssetDiscovery(client, config)
    
    results = {
        "table_fqn": table_fqn,
        "found": False,
        "table_description": None,
        "table_tags": [],
        "columns_total": 0,
        "columns_with_description": 0,
        "columns_with_tags": 0,
        "column_details": []
    }
    
    try:
        # Fetch the table
        print(f"\n🔍 Fetching table: {table_fqn}")
        
        table = discovery.get_asset_by_fqn(
            AssetType.TABLES,
            table_fqn,
            fields=["columns", "tags", "owners", "description"]
        )
        
        if not table:
            print(f"\n❌ Table not found: {table_fqn}")
            return results
        
        results["found"] = True
        
        # Table-level info
        print_header("TABLE INFORMATION")
        print(f"  Name: {table.name}")
        print(f"  FQN:  {table.fullyQualifiedName}")
        print(f"  ID:   {table.id}")
        
        # Table description
        if table.description:
            results["table_description"] = table.description
            desc_preview = table.description[:100] + "..." if len(table.description) > 100 else table.description
            print(f"\n  ✅ Description: {desc_preview}")
        else:
            print(f"\n  ❌ Description: NOT SET")
        
        # Table tags
        if table.tags:
            results["table_tags"] = [t.tagFQN for t in table.tags]
            print(f"\n  ✅ Tags ({len(table.tags)}):")
            for tag in table.tags:
                print(f"     - {tag.tagFQN}")
        else:
            print(f"\n  ⚠️  Tags: None")
        
        # Owner
        if table.owner:
            print(f"\n  ✅ Owner: {table.owner.name} ({table.owner.type})")
        else:
            print(f"\n  ⚠️  Owner: NOT SET")
        
        # Column-level verification
        print_header("COLUMN ENRICHMENTS")
        
        columns = table.columns or []
        results["columns_total"] = len(columns)
        
        columns_with_desc = 0
        columns_with_tags = 0
        
        for col in columns:
            col_name = col.get("name", "?")
            col_desc = col.get("description", "")
            col_tags = col.get("tags", [])
            
            has_desc = bool(col_desc)
            has_tags = bool(col_tags)
            
            if has_desc:
                columns_with_desc += 1
            if has_tags:
                columns_with_tags += 1
            
            # Store details
            results["column_details"].append({
                "name": col_name,
                "has_description": has_desc,
                "description": col_desc[:80] + "..." if col_desc and len(col_desc) > 80 else col_desc,
                "tags": [t.get("tagFQN", "?") for t in col_tags]
            })
        
        results["columns_with_description"] = columns_with_desc
        results["columns_with_tags"] = columns_with_tags
        
        # Print column summary
        desc_pct = (columns_with_desc / len(columns) * 100) if columns else 0
        tags_pct = (columns_with_tags / len(columns) * 100) if columns else 0
        
        print(f"\n  Total Columns: {len(columns)}")
        print(f"  With Description: {columns_with_desc} ({desc_pct:.1f}%)")
        print(f"  With Tags: {columns_with_tags} ({tags_pct:.1f}%)")
        
        # Print detailed column info
        print_header("COLUMN DETAILS")
        
        for i, col in enumerate(columns):
            col_name = col.get("name", "?")
            col_desc = col.get("description", "")
            col_tags = col.get("tags", [])
            
            # Status indicators
            desc_status = "✅" if col_desc else "❌"
            tags_status = "✅" if col_tags else "⚪"
            
            print(f"\n  [{i+1:3d}] {col_name}")
            
            if col_desc:
                desc_preview = col_desc[:70] + "..." if len(col_desc) > 70 else col_desc
                print(f"        {desc_status} Desc: {desc_preview}")
            else:
                print(f"        {desc_status} Desc: NOT SET")
            
            if col_tags:
                tag_names = [t.get("tagFQN", "?") for t in col_tags]
                print(f"        {tags_status} Tags: {', '.join(tag_names)}")
        
        # Summary
        print_header("VERIFICATION SUMMARY")
        
        all_good = True
        
        if results["table_description"]:
            print("  ✅ Table has description")
        else:
            print("  ❌ Table missing description")
            all_good = False
        
        if desc_pct >= 90:
            print(f"  ✅ {desc_pct:.1f}% columns have descriptions")
        elif desc_pct >= 50:
            print(f"  ⚠️  {desc_pct:.1f}% columns have descriptions (partial)")
        else:
            print(f"  ❌ Only {desc_pct:.1f}% columns have descriptions")
            all_good = False
        
        if tags_pct > 0:
            print(f"  ✅ {columns_with_tags} columns have sensitivity/PII tags")
        else:
            print(f"  ⚠️  No columns have tags")
        
        if all_good:
            print("\n  🎉 Enrichment verification PASSED!")
        else:
            print("\n  ⚠️  Some enrichments may be missing")
        
        return results
        
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()
        return results
        
    finally:
        client.close()


def main():
    """Main entry point."""
    print("=" * 70)
    print("  OPENMETADATA ENRICHMENT VERIFICATION")
    print("=" * 70)
    
    table_fqn = TABLE_FQN
    print(f"\n🎯 Target: {table_fqn}")
    
    results = verify_table_enrichments(table_fqn)
    
    print("\n" + "=" * 70)
    print("  DONE")
    print("=" * 70 + "\n")
    
    # Return exit code based on results
    if results["found"] and results["columns_with_description"] > 0:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
