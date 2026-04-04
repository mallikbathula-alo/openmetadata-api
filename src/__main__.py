#!/usr/bin/env python3
"""
OpenMetadata Enrichment Agent - CLI Entry Point
================================================

Run the enrichment agent from the command line.

Usage:
    # Using module execution
    python -m src
    
    # With options
    python -m src --dry-run --asset-types tables,dashboards
    
    # Test connection only
    python -m src --test-connection

Environment Variables:
    See .env.example for all configuration options.
    Key variables:
    - SDM_PROXY_BASE_URL: SDM proxy endpoint
    - OM_SERVER_URL: OpenMetadata server URL
    - OM_JWT_TOKEN: Authentication token
"""

import argparse
import sys
import json
from pathlib import Path

# Add parent directory to path for development
sys.path.insert(0, str(Path(__file__).parent.parent))

from .config import AgentConfig
from .agent import EnrichmentAgent


def parse_args():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="OpenMetadata Enrichment Agent - Enrich metadata assets via SDM proxy",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run with defaults from .env
  python -m src

  # Dry run mode (no changes made)
  python -m src --dry-run

  # Process only tables
  python -m src --asset-types tables

  # Limit to 10 assets (for testing)
  python -m src --max-assets 10

  # Test connection only
  python -m src --test-connection
        """
    )
    
    parser.add_argument(
        "--env-file",
        type=str,
        default=None,
        help="Path to .env file (default: auto-detect)"
    )
    
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate enrichment without making changes"
    )
    
    parser.add_argument(
        "--asset-types",
        type=str,
        default=None,
        help="Comma-separated asset types to process (e.g., tables,dashboards)"
    )
    
    parser.add_argument(
        "--max-assets",
        type=int,
        default=None,
        help="Maximum number of assets to process"
    )
    
    parser.add_argument(
        "--test-connection",
        action="store_true",
        help="Test connection to OM and exit"
    )
    
    parser.add_argument(
        "--output-json",
        action="store_true",
        help="Output summary as JSON"
    )
    
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose (DEBUG) logging"
    )
    
    return parser.parse_args()


def main():
    """Main entry point for CLI execution."""
    args = parse_args()
    
    try:
        # Load configuration
        config = AgentConfig.load_from_env(args.env_file)
        
        # Override config with CLI args
        if args.dry_run:
            config.enrichment.dry_run = True
        
        if args.asset_types:
            config.enrichment.asset_types = [
                t.strip() for t in args.asset_types.split(',')
            ]
        
        if args.verbose:
            config.logging.level = "DEBUG"
        
        # Create and run agent
        with EnrichmentAgent(config) as agent:
            
            # Test connection mode
            if args.test_connection:
                print("Testing connection to OpenMetadata via SDM proxy...")
                if agent.test_connection():
                    print("✓ Connection successful!")
                    sys.exit(0)
                else:
                    print("✗ Connection failed. Check logs for details.")
                    sys.exit(1)
            
            # Run enrichment
            print(f"Starting enrichment run...")
            print(f"  Asset types: {config.enrichment.asset_types}")
            print(f"  Dry run: {config.enrichment.dry_run}")
            print()
            
            summary = agent.run(max_assets=args.max_assets)
            
            # Output results
            if args.output_json:
                print(json.dumps(summary.to_dict(), indent=2))
            else:
                print()
                print("=" * 50)
                print("ENRICHMENT RUN COMPLETE")
                print("=" * 50)
                print(f"Duration: {summary.duration_seconds}s")
                print(f"Assets discovered: {summary.assets_discovered}")
                print(f"Assets processed: {summary.assets_processed}")
                print()
                print("Enrichments applied:")
                print(f"  - Descriptions: {summary.descriptions_added}")
                print(f"  - Tags: {summary.tags_added}")
                print(f"  - Owners: {summary.owners_set}")
                print(f"  - Custom properties: {summary.custom_properties_set}")
                print(f"  - Glossary terms: {summary.glossary_terms_added}")
                print()
                print(f"Errors: {summary.errors}")
                print(f"Success rate: {summary.success_rate:.1f}%")
            
            # Exit with error code if there were failures
            if summary.errors > 0:
                sys.exit(1)
            
    except ValueError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        sys.exit(2)
    
    except KeyboardInterrupt:
        print("\nInterrupted by user")
        sys.exit(130)
    
    except Exception as e:
        print(f"Unexpected error: {e}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
