# OpenMetadata Enrichment Agent

A Python agent that programmatically connects to OpenMetadata via an SDM (StringDM) proxy and enriches metadata assets with descriptions, tags, owners, custom properties, and glossary term linkages.

## Features

- **Proxy-Aware**: Routes all traffic through SDM proxy with proper authentication
- **Multi-Asset Support**: Handles tables, dashboards, pipelines, topics, and more
- **Pagination**: Efficiently handles large catalogs with cursor-based pagination
- **Retry Logic**: Exponential backoff for transient failures
- **Structured Logging**: JSON audit logs for all operations
- **Dry Run Mode**: Test enrichment rules without making changes
- **Idempotent**: Safe to run multiple times (skips already-enriched assets)
- **LLM-Powered Enrichment**: Uses Anthropic Claude to auto-generate descriptions, detect PII, and suggest tags

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
# Copy the example config
cp .env.example .env

# Edit with your values
vim .env
```

Required environment variables:
- `SDM_PROXY_BASE_URL` - SDM proxy endpoint
- `OM_SERVER_URL` - OpenMetadata server URL  
- `OM_JWT_TOKEN` - OpenMetadata admin JWT token

### 3. Test Connection

```bash
python -m src --test-connection
```

### 4. Run Enrichment

```bash
# Dry run first
python -m src --dry-run

# Full run
python -m src
```

## Architecture

```
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│                 │     │                 │     │                 │
│  Enrichment     │────▶│   SDM Proxy     │────▶│  OpenMetadata   │
│  Agent          │     │                 │     │  Server         │
│                 │     │                 │     │                 │
└─────────────────┘     └─────────────────┘     └─────────────────┘
        │                       │                       │
        ▼                       ▼                       ▼
   OM Auth Headers      Proxy Auth Headers        API Processing
   (Bearer JWT)         (X-SDM-Auth-Token)        JSON Responses
```

## Project Structure

```
openmetadata/
├── src/
│   ├── __init__.py        # Package exports
│   ├── __main__.py        # CLI entry point
│   ├── agent.py           # Main orchestrator
│   ├── config.py          # Configuration management
│   ├── discovery.py       # Asset discovery
│   ├── enrichment.py      # Metadata enrichment
│   ├── http_client.py     # Proxy-aware HTTP client
│   ├── logging_module.py  # Structured logging
│   └── llm_enrichment.py  # LLM-powered enrichment (Anthropic Claude)
├── examples/
│   └── llm_enrichment_example.py  # LLM usage examples
├── config/
│   ├── glossary_mappings.json   # Glossary term patterns
│   └── custom_properties.json   # Default custom properties
├── logs/                  # Log output directory
├── .env.example          # Configuration template
├── requirements.txt      # Python dependencies
└── README.md            # This file
```

## OpenMetadata Concepts

### Entity FQN (Fully Qualified Name)

Every entity in OpenMetadata has a unique FQN that encodes its location:

| Entity Type | FQN Format | Example |
|------------|------------|---------|
| Table | `service.database.schema.table` | `snowflake_prod.analytics.public.users` |
| Dashboard | `service.dashboard` | `looker_prod.executive_kpis` |
| Pipeline | `service.pipeline` | `airflow_prod.daily_etl` |
| Topic | `service.topic` | `kafka_prod.user_events` |

### EntityReference

Links between entities use `EntityReference` objects containing:
- `id`: UUID of the referenced entity
- `type`: Entity type (`user`, `team`, `tag`, etc.)
- `name`: Display name
- `fullyQualifiedName`: FQN for lookup

### PATCH vs PUT Semantics

**PUT**: Replaces the entire entity. Any field not in the request is removed.

**PATCH**: Partial update using JSON Patch (RFC 6902). Only specified fields are modified.

```json
// PATCH request body
[
  {"op": "add", "path": "/description", "value": "My description"},
  {"op": "add", "path": "/tags/-", "value": {"tagFQN": "PII.Sensitive"}}
]
```

The agent uses PATCH for all updates to avoid accidentally removing existing metadata.

### Tag Structure

Tags are organized hierarchically:
- **Classification**: Category (e.g., "PII", "Tier")
- **Tag**: Specific tag (e.g., "Sensitive", "Tier1")
- **TagFQN**: `Classification.Tag` (e.g., "PII.Sensitive")

## Usage Examples

### Basic Usage

```python
from src import EnrichmentAgent, AgentConfig

# Load config from environment
config = AgentConfig.load_from_env()

# Run enrichment
with EnrichmentAgent(config) as agent:
    summary = agent.run()
    print(f"Processed {summary.assets_processed} assets")
```

### Enrich Single Asset

```python
with EnrichmentAgent(config) as agent:
    results = agent.enrich_single_asset(
        asset_type="tables",
        asset_fqn="snowflake.analytics.public.users",
        operations={
            "description": "User account information",
            "tags": ["PII.Sensitive", "Tier.Tier1"],
            "owner": {"fqn": "data_engineering", "type": "team"}
        }
    )
```

### Custom Enrichment Rules

```python
def classify_pii(asset, enricher):
    """Custom rule to tag tables with email columns as PII."""
    if asset.columns:
        for col in asset.columns:
            if "email" in col.get("name", "").lower():
                return [enricher.add_tag(asset, "PII.Email")]
    return []

with EnrichmentAgent(config) as agent:
    agent.add_enrichment_rule(classify_pii)
    agent.run()
```

### Using Discovery Directly

```python
from src import AssetDiscovery, AssetType, create_client

client = create_client(config)
discovery = AssetDiscovery(client, config)

# Iterate over all tables
for table in discovery.discover_assets(AssetType.TABLES):
    print(f"Found: {table.fullyQualifiedName}")
    if not table.has_description():
        print("  - Missing description!")
```

## LLM-Powered Enrichment

The agent supports AI-powered metadata enrichment using Anthropic's Claude model. This enables:

- **Auto-generated descriptions** for tables and columns
- **PII/sensitivity detection** based on column names and types
- **Tag suggestions** matching your organization's taxonomy
- **Glossary term recommendations**

### Setup

```bash
# Install anthropic package
pip install anthropic

# Set API key
export ANTHROPIC_API_KEY=sk-ant-your-key-here
```

### Basic Usage

```python
from src.llm_enrichment import LLMEnricher, LLMConfig

# Initialize LLM enricher
config = LLMConfig.from_env()
llm = LLMEnricher(config)

# Generate enrichments for a table
enrichment = llm.enrich_table(discovered_asset)

print(f"Description: {enrichment.description}")
print(f"Suggested tags: {enrichment.suggested_tags}")
print(f"Data domain: {enrichment.data_domain}")

# Check columns for sensitive data
for col in enrichment.column_enrichments:
    if col.sensitivity:
        print(f"⚠️  {col.column_name}: {col.sensitivity.value}")
        print(f"   Reason: {col.reasoning}")
```

### PII Detection

```python
# Scan for PII columns only
pii_columns = llm.detect_pii_columns(table_asset)

for col in pii_columns:
    print(f"Sensitive column: {col.column_name}")
    print(f"  Type: {col.sensitivity.value}")
    print(f"  Confidence: {col.confidence:.0%}")
```

### Integrate with Agent

```python
def llm_enrichment_rule(asset, om_enricher):
    """Custom rule using LLM to generate metadata."""
    enrichment = llm.enrich_table(asset)
    
    results = []
    if enrichment.description and enrichment.confidence >= 0.7:
        results.append(om_enricher.add_description(asset, enrichment.description))
    
    for tag in enrichment.suggested_tags:
        results.append(om_enricher.add_tag(asset, tag))
    
    return results

# Add to agent
agent.add_enrichment_rule(llm_enrichment_rule)
```

### LLM Configuration

| Environment Variable | Description | Default |
|---------------------|-------------|---------|
| `ANTHROPIC_API_KEY` | Anthropic API key (required) | - |
| `ANTHROPIC_MODEL` | Claude model to use | `claude-sonnet-4-20250514` |
| `LLM_TEMPERATURE` | Response creativity (0-1) | `0.3` |
| `LLM_DETECT_SENSITIVITY` | Enable PII detection | `true` |
| `LLM_ORGANIZATION_CONTEXT` | Business context for better suggestions | - |
| `LLM_AVAILABLE_TAGS` | Valid tags in your OM instance | - |

## CLI Reference

```bash
# Show help
python -m src --help

# Test connection
python -m src --test-connection

# Dry run (no changes)
python -m src --dry-run

# Process specific asset types
python -m src --asset-types tables,dashboards

# Limit assets (for testing)
python -m src --max-assets 10

# Output JSON summary
python -m src --output-json

# Verbose logging
python -m src -v
```

## Error Handling

The agent handles these HTTP errors:

| Code | Error Type | Behavior |
|------|-----------|----------|
| 401 | `AuthenticationError` | Invalid/expired token - fails immediately |
| 403 | `AuthorizationError` | Missing permissions - logs and continues |
| 404 | `NotFoundError` | Asset not found - skips asset |
| 429 | `RateLimitError` | Rate limit - retries with backoff |
| 5xx | `ServerError` | Server error - retries with backoff |

Retry configuration in `.env`:
```bash
MAX_RETRY_ATTEMPTS=5
RETRY_BACKOFF_MULTIPLIER=2
RETRY_MAX_WAIT_SECONDS=60
```

## Logging

Logs are JSON-formatted for easy parsing:

```json
{
  "timestamp": "2024-01-15T10:30:00+00:00",
  "level": "INFO",
  "event": "tag_added_completed",
  "asset_fqn": "snowflake.analytics.public.users",
  "asset_type": "tables",
  "operation": "add_tag",
  "status": "success",
  "new_value": "PII.Sensitive",
  "duration_ms": 245.3
}
```

Configure in `.env`:
```bash
LOG_LEVEL=INFO
LOG_FORMAT=json
LOG_FILE_PATH=./logs/enrichment_agent.log
```

## Extending the Agent

### Adding New Enrichment Logic

1. Create a rule function:
```python
def my_rule(asset, enricher):
    # Check conditions
    if should_enrich(asset):
        return [enricher.add_description(asset, "Generated description")]
    return []
```

2. Register with agent:
```python
agent.add_enrichment_rule(my_rule)
```

### Custom HTTP Handling

```python
from src import ProxyAwareClient, AgentConfig

config = AgentConfig.load_from_env()
client = ProxyAwareClient(config)

# Make direct API calls
response = client.get("/api/v1/tables", params={"limit": 10})
```

## Troubleshooting

### Connection Issues

1. Check proxy URL is correct
2. Verify SDM auth token is valid
3. Ensure OM JWT hasn't expired
4. Check SSL certificate paths

### Authentication Failures

- 401 errors: Regenerate JWT token in OM Admin Console
- 403 errors: Check bot/user has admin permissions

### Rate Limiting

If hitting 429 errors frequently:
1. Increase `MAX_RETRY_ATTEMPTS`
2. Reduce `PAGINATION_LIMIT`
3. Add delays between assets

## License

MIT License - See LICENSE file for details.
