# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is an **OpenMetadata Enrichment Agent** — a Python agent that connects to OpenMetadata via an SDM (StrongDM) proxy to enrich metadata assets with descriptions, tags, owners, custom properties, and glossary term linkages. LLM-powered enrichment uses Anthropic Claude.

## Setup & Running

```bash
# Install dependencies
pip install -r requirements.txt

# Configure environment (copy and fill in)
cp .env.example .env  # or create .env with required vars

# Required environment variables:
# SDM_PROXY_BASE_URL=<sdm-proxy-url>
# OM_SERVER_URL=<openmetadata-server-url>
# OM_JWT_TOKEN=<jwt-token>
# ANTHROPIC_API_KEY=<key>  # optional, for LLM enrichment

# Run the agent
python -m src
python -m src --dry-run              # simulate without changes
python -m src --test-connection      # verify connectivity only
python -m src --asset-types tables,dashboards --max-assets 10
python -m src --output-json -v       # verbose with JSON summary
```

## Utility Scripts

```bash
# Enrich a single specific table (configure TABLE_CONFIG inside the script)
python scripts/enrich_specific_table.py

# Verify enrichments were applied to a table (configure TABLE_FQN inside)
python scripts/verify_enrichments.py

# Soft-delete schemas from a database (configure DATABASE_FQN inside)
python scripts/soft_delete_schemas.py
```

There are no automated tests. Manual testing uses `--dry-run`, `--test-connection`, and the verification script.

## Architecture

The system routes all OpenMetadata API calls through an SDM proxy:
```
Enrichment Agent → SDM Proxy → OpenMetadata Server
```

### Core Modules (`src/`)

| Module | Role |
|--------|------|
| `agent.py` | Main orchestrator; context manager; `EnrichmentAgent.run()` is the top-level entry point |
| `config.py` | All configuration via dataclasses; loaded from env via `AgentConfig.load_from_env()` |
| `http_client.py` | `ProxyAwareClient` — dual-auth HTTP client (SDM proxy token + OM JWT), retry logic, exception hierarchy |
| `discovery.py` | `AssetDiscovery` — paginated iteration over OM assets; returns `DiscoveredAsset` objects |
| `enrichment.py` | `MetadataEnricher` — applies JSON Patch (RFC 6902) operations to OM assets; auto-provisions missing entities |
| `llm_enrichment.py` | `LLMEnricher` — uses Anthropic Claude to generate descriptions, detect PII, suggest tags/glossary terms |
| `asset_provisioner.py` | `AssetProvisioner` — idempotent `get_or_create_*()` for users, teams, tags, glossary terms |
| `logging_module.py` | Structured JSON audit logging with per-operation fields |
| `__main__.py` | CLI entrypoint (argparse) |

### Key Data Flow

1. `AgentConfig.load_from_env()` builds configuration
2. `EnrichmentAgent.__enter__()` initializes `ProxyAwareClient`, `AssetDiscovery`, `MetadataEnricher`
3. `agent.run()` iterates discovered assets via `AssetDiscovery.discover_assets()`
4. For each asset, registered enrichment rules are applied; `MetadataEnricher` sends PATCH requests
5. If LLM enrichment is enabled, `LLMEnricher.enrich_table()` generates metadata before patching

### Adding Custom Enrichment Rules

```python
agent = EnrichmentAgent(config)
agent.add_enrichment_rule(lambda asset, enricher: enricher.add_tag(asset, "my-tag"))
agent.run()
```

### FQN Convention

Assets are identified by fully-qualified names in the format:
`service.database.schema.table` (e.g., `mysql_prod.ecommerce.public.orders`)

### Configuration Files

- `config/custom_properties.json` — default values for custom OM extension fields (must be pre-defined in OM Type settings before use)
- `config/glossary_mappings.json` — substring pattern → glossary term FQN mappings for automatic glossary linking

### Exception Hierarchy (`http_client.py`)

`OMAPIError` → `AuthenticationError`, `AuthorizationError`, `NotFoundError`, `RateLimitError`, `ServerError`, `ProxyError`

All are raised by `ProxyAwareClient` and can be caught in enrichment rules or agent code.
