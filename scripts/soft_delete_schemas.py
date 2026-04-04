#!/usr/bin/env python3
"""
Soft Delete Schemas from OpenMetadata
======================================

This script soft deletes (logically deletes) all schemas from a specified 
database EXCEPT for a protected list of schemas.

Soft delete in OpenMetadata:
- Sets the 'deleted' flag to true
- Hides the schema from normal UI views
- Can be restored via the "Show Deleted" filter
- Does NOT permanently remove data

Usage:
    # Preview what would be deleted (dry run)
    python src/soft_delete_schemas.py --dry-run
    
    # Actually perform the soft delete
    python src/soft_delete_schemas.py
    
    # Delete from a different database
    DATABASE_FQN="Redshift-Dev-Connection.prod" python src/soft_delete_schemas.py

Configuration:
    Edit DATABASE_FQN and PROTECTED_SCHEMAS below, or use environment variables.
"""

import os
import sys
from pathlib import Path
from typing import List, Optional
from dataclasses import dataclass

# Add parent to path if running directly
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
load_dotenv()

from src.config import AgentConfig
from src.http_client import create_client, ProxyAwareClient
from src.discovery import AssetDiscovery


# ============================================================================
# CONFIGURATION
# ============================================================================

# Database to process (service.database format)
DATABASE_FQN = os.getenv(
    "DATABASE_FQN",
    "Redshift-Dev-Connection.dev"
)

# Schemas to protect (will NOT be deleted)
PROTECTED_SCHEMAS = os.getenv(
    "PROTECTED_SCHEMAS",
    "bronze,silver,gold"
).lower().split(",")

# Dry run mode - set to False to actually delete
DRY_RUN = os.getenv("SOFT_DELETE_DRY_RUN", "true").lower() == "true"


# ============================================================================
# DATA CLASSES
# ============================================================================

@dataclass
class SchemaInfo:
    """Information about a schema."""
    id: str
    name: str
    fqn: str
    description: Optional[str] = None
    deleted: bool = False


# ============================================================================
# FUNCTIONS
# ============================================================================

def list_schemas(client: ProxyAwareClient, database_fqn: str) -> List[SchemaInfo]:
    """
    List all schemas in a database.
    
    Args:
        client: HTTP client
        database_fqn: Fully qualified name of the database (service.database)
        
    Returns:
        List of SchemaInfo objects
    """
    schemas = []
    after_cursor = None
    
    while True:
        params = {
            "database": database_fqn,
            "limit": 100,
            "fields": "owners,tags"
        }
        
        if after_cursor:
            params["after"] = after_cursor
        
        response = client.get("/api/v1/databaseSchemas", params=params)
        
        if not response.data:
            break
        
        data = response.data.get("data", [])
        
        for schema_data in data:
            schema = SchemaInfo(
                id=schema_data.get("id", ""),
                name=schema_data.get("name", ""),
                fqn=schema_data.get("fullyQualifiedName", ""),
                description=schema_data.get("description"),
                deleted=schema_data.get("deleted", False)
            )
            schemas.append(schema)
        
        # Check for more pages
        paging = response.data.get("paging", {})
        after_cursor = paging.get("after")
        
        if not after_cursor:
            break
    
    return schemas


def soft_delete_schema(client: ProxyAwareClient, schema_id: str, schema_fqn: str) -> bool:
    """
    Soft delete a schema by ID.
    
    Args:
        client: HTTP client
        schema_id: UUID of the schema
        schema_fqn: FQN for logging
        
    Returns:
        True if successful, False otherwise
    """
    try:
        # OpenMetadata DELETE with hardDelete=false (default) performs soft delete
        response = client.delete(
            f"/api/v1/databaseSchemas/{schema_id}",
            params={"hardDelete": "false", "recursive": "true"}
        )
        return response.is_success
    except Exception as e:
        print(f"    ❌ Error: {e}")
        return False


def main():
    """Main entry point."""
    print("=" * 70)
    print("  OPENMETADATA SCHEMA SOFT DELETE")
    print("=" * 70)
    
    # Parse command line args
    dry_run = DRY_RUN
    if "--dry-run" in sys.argv:
        dry_run = True
    elif "--execute" in sys.argv or "--no-dry-run" in sys.argv:
        dry_run = False
    
    print(f"\n📦 Database: {DATABASE_FQN}")
    print(f"🛡️  Protected Schemas: {', '.join(PROTECTED_SCHEMAS)}")
    print(f"🔍 Mode: {'DRY RUN (preview only)' if dry_run else '⚠️  LIVE - Will delete!'}")
    
    if not dry_run:
        print("\n" + "!" * 70)
        print("  WARNING: This will SOFT DELETE schemas!")
        print("  They can be restored from the 'Show Deleted' filter in UI.")
        print("!" * 70)
        
        confirm = input("\nType 'yes' to confirm: ")
        if confirm.lower() != "yes":
            print("\n❌ Aborted by user.")
            return 1
    
    # Initialize client
    print("\n🔌 Connecting to OpenMetadata...")
    config = AgentConfig.load_from_env()
    client = create_client(config)
    
    try:
        # List all schemas
        print(f"\n📋 Listing schemas in {DATABASE_FQN}...")
        schemas = list_schemas(client, DATABASE_FQN)
        
        if not schemas:
            print(f"\n⚠️  No schemas found in database: {DATABASE_FQN}")
            print("   Check if the database FQN is correct.")
            return 1
        
        print(f"\n   Found {len(schemas)} schemas total")
        
        # Categorize schemas
        protected = []
        to_delete = []
        already_deleted = []
        
        for schema in schemas:
            schema_name_lower = schema.name.lower()
            
            if schema.deleted:
                already_deleted.append(schema)
            elif schema_name_lower in PROTECTED_SCHEMAS:
                protected.append(schema)
            else:
                to_delete.append(schema)
        
        # Print summary
        print("\n" + "=" * 70)
        print("  SCHEMA CLASSIFICATION")
        print("=" * 70)
        
        print(f"\n🛡️  PROTECTED (will NOT delete): {len(protected)}")
        for schema in protected:
            print(f"    ✅ {schema.name} ({schema.fqn})")
        
        print(f"\n🗑️  TO DELETE: {len(to_delete)}")
        for schema in to_delete:
            print(f"    ❌ {schema.name} ({schema.fqn})")
        
        if already_deleted:
            print(f"\n⚪ ALREADY DELETED: {len(already_deleted)}")
            for schema in already_deleted:
                print(f"    ⚪ {schema.name} (already soft-deleted)")
        
        if not to_delete:
            print("\n✅ No schemas to delete. All schemas are either protected or already deleted.")
            return 0
        
        # Perform deletion
        print("\n" + "=" * 70)
        print(f"  {'DRY RUN - PREVIEW' if dry_run else 'EXECUTING SOFT DELETE'}")
        print("=" * 70)
        
        success_count = 0
        fail_count = 0
        
        for schema in to_delete:
            if dry_run:
                print(f"\n  [DRY RUN] Would soft delete: {schema.name}")
                print(f"            FQN: {schema.fqn}")
                print(f"            ID:  {schema.id}")
                success_count += 1
            else:
                print(f"\n  🗑️  Soft deleting: {schema.name}")
                print(f"      FQN: {schema.fqn}")
                
                success = soft_delete_schema(client, schema.id, schema.fqn)
                
                if success:
                    print(f"      ✅ Soft deleted successfully")
                    success_count += 1
                else:
                    print(f"      ❌ Failed to delete")
                    fail_count += 1
        
        # Final summary
        print("\n" + "=" * 70)
        print("  SUMMARY")
        print("=" * 70)
        
        if dry_run:
            print(f"\n  📝 DRY RUN COMPLETE")
            print(f"     Would delete: {success_count} schemas")
            print(f"     Protected:    {len(protected)} schemas")
            print(f"\n  👉 Run with --execute or --no-dry-run to actually delete")
        else:
            print(f"\n  ✅ Deleted:   {success_count} schemas")
            print(f"  ❌ Failed:    {fail_count} schemas")
            print(f"  🛡️  Protected: {len(protected)} schemas")
            
            if success_count > 0:
                print(f"\n  💡 To restore deleted schemas:")
                print(f"     1. Go to OpenMetadata UI")
                print(f"     2. Navigate to Database Schemas")
                print(f"     3. Click 'Show Deleted' filter")
                print(f"     4. Select schema and click 'Restore'")
        
        print("\n" + "=" * 70)
        print("  DONE")
        print("=" * 70 + "\n")
        
        return 0 if fail_count == 0 else 1
        
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()
        return 1
        
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
