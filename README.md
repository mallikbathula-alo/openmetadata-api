# OpenMetadata Enrichment API

Python CLI modules for enriching and cataloging OpenMetadata assets. The repo
focuses on practical operational workflows: glossary import, deterministic
schema enrichment, LLM-assisted schema/tag enrichment, SharePoint DSR discovery,
Silver table batch cleanup, and ThoughtSpot BI lineage ingestion.

Most commands are dry-run by default. Commands that modify OpenMetadata require
an explicit `--apply` flag.

## Repository Map

| Path | Purpose |
| --- | --- |
| `src/` | Shared configuration, logging, HTTP client, retry, proxy, and asset provisioning utilities. |
| `schema_enrichment/` | Deterministic DBT table-description parsing into OpenMetadata schema columns, plus conservative glossary/tag matching. |
| `glossary_enrichment/` | Local CSV glossary import, rebuild, delete, and summarize workflows for OpenMetadata glossaries. |
| `metrics_enrichment/` | Local CSV metric summarize/provision workflows for OpenMetadata metrics. |
| `llm_schema_enrichment/` | OpenAI-assisted table/column descriptions, glossary terms, and classification tags. |
| `sharepoint_dsr_classification/` | Microsoft Graph crawler and DSR classifier that publishes SharePoint documents as OpenMetadata containers. |
| `silver_schema_batch/` | End-to-end Silver table cleanup and enrichment orchestration with checkpoint/resume, retries, and verification. |
| `thoughtspot_lineage/` | ThoughtSpot Liveboard/model extraction and OpenMetadata table-to-BI lineage creation. |
| `config/` | Module-specific JSON configs and curated bootstrap catalogs. |
| `tests/` | Unit tests for the main workflows and patching/provisioning behavior. |
| `logs/` | Runtime audits, checkpoints, summaries, plans, and batch output files. |
| `skills/openmetadata-enrichment/SKILL.md` | Repo-specific Codex skill for future developers working in this codebase. |

## What The Modules Do

### `glossary_enrichment`

Reads local glossary CSV files, creates missing OpenMetadata glossaries and
glossary terms, rebuilds a single glossary, or hard-deletes all glossaries when
requested. By default it reads CSVs from `~/Downloads/glossaries`.

Special CSV handling:

- `Governance_Parents.csv` rows become first-level glossaries such as
  `Customer_Metrics`.
- `Governance_Children.csv` rows with parents like
  `Governance.Customer_Metrics` become direct terms under `Customer_Metrics`.
- Nested parents are auto-created when needed.

### `schema_enrichment`

Reads DBT-style documentation already stored in OpenMetadata table descriptions,
parses the `Column Descriptions` markdown section, and patches OpenMetadata
Schema tab columns. It also attaches existing glossary terms and tags through
conservative rule-based matching. This module does not use OpenAI.

CSV glossary files are used for matching only. Use `glossary_enrichment` when
you need to create, rebuild, or delete glossary objects in OpenMetadata.

### `metrics_enrichment`

Reads local metric CSV files, summarizes CSV/live metrics grouped by metric type,
and provisions missing OpenMetadata metric definitions.

### `llm_schema_enrichment`

Builds compact table context from OpenMetadata schema, DBT docs, current labels,
SQL/query snippets when available, existing glossary/tag candidates, and the
retail personal-data bootstrap catalog. It sends that context to OpenAI and can
patch table/column descriptions, glossary terms, and tags.

It can create missing glossary terms, tags, and classifications during `--apply`,
but batch jobs normally disable creation unless explicitly allowed.

### `sharepoint_dsr_classification`

Crawls configured SharePoint targets with Microsoft Graph, extracts bounded text
from PDF, Word, Excel, and PowerPoint files, runs local sensitive-data detectors,
optionally asks OpenAI for DSR classification, and publishes documents into
OpenMetadata as searchable `Container` assets.

### `silver_schema_batch`

Coordinates the operational Silver-table workflow:

- Discover exact, prefix, or glob table FQNs.
- Baseline missing descriptions, duplicate normalized columns, and Data Product mappings.
- Remove Data Product mappings during apply unless `--keep-data-products` is set.
- Run `llm_schema_enrichment` with existing taxonomy only by default.
- Verify OpenMetadata readback after each pass.
- Retry only residual tables with blank column descriptions.
- Write checkpoint, heartbeat, quarantine, and final summary artifacts.

### `thoughtspot_lineage`

Connects to ThoughtSpot REST APIs, exports Liveboard/model TML, extracts upstream
warehouse table references, resolves OpenMetadata table FQNs, creates/reuses
ThoughtSpot dashboard and dashboardDataModel assets, and adds lineage:

```text
OpenMetadata table -> ThoughtSpot dashboardDataModel -> ThoughtSpot dashboard
```

## Setup

Use Python 3.10+.

```bash
pip install -r requirements.txt
pip install -r requirements-test.txt
```

Copy `.env.example` to `.env` and fill in the secrets. Do not commit `.env`.

Core OpenMetadata settings:

```bash
SDM_PROXY_BASE_URL=https://catalog.dev.alodata.systems
OM_SERVER_URL=https://catalog.dev.alodata.systems/api
OM_JWT_TOKEN=<openmetadata-jwt-token>
SDM_HTTP_PROXY=
SDM_SSL_VERIFY=true
```

OpenAI-backed modules:

```bash
OPENAI_API_KEY=<openai-api-key>
```

SharePoint DSR classification:

```bash
MS_TENANT_ID=<azure-tenant-id>
MS_CLIENT_ID=<azure-app-client-id>
MS_CLIENT_SECRET=<azure-client-secret>
```

ThoughtSpot lineage:

```bash
TS_HOST=https://your-thoughtspot-host
TS_USER=<thoughtspot-service-account-username>
TS_PASSWORD=<thoughtspot-service-account-password>
TS_SERVICE_NAME=ThoughtSpot
TS_VERIFY_SSL=true
```

ThoughtSpot can also use trusted auth (`TS_USER` + `TS_SECRET_KEY`) or
`TS_API_TOKEN`; see [thoughtspot_lineage/README.md](thoughtspot_lineage/README.md).

## Configuration

Each module has a JSON config with environment-variable overrides:

| Config | Used By |
| --- | --- |
| `config/glossary_enrichment.json` | Local CSV glossary import/delete/rebuild. |
| `config/metrics_enrichment.json` | Local CSV metric summarize/provision. |
| `config/schema_enrichment.json` | Deterministic DBT-to-schema enrichment and matching thresholds. |
| `config/llm_schema_enrichment.json` | OpenAI model, creation policy, candidate limits, audit logs, and bootstrap catalog path. |
| `config/sharepoint_dsr_classification.json` | SharePoint targets, detector/classification policy, and publishing settings. |
| `config/thoughtspot_lineage.json` | ThoughtSpot-to-OpenMetadata table resolution prefixes and schema aliases. |
| `config/retail_personal_data_tags.json` | Curated personal-data tag bootstrap catalog for LLM enrichment. |

Important environment overrides:

```bash
SCHEMA_ENRICH_GLOSSARY_CSV_DIR=~/Downloads/glossaries
GLOSSARY_ENRICH_CSV_DIR=~/Downloads/glossaries
SHAREPOINT_DSR_CONFIG=config/sharepoint_dsr_classification.json
SHAREPOINT_DSR_OPENAI_MODEL=gpt-5.4-mini
```

## Recommended Workflow

1. Confirm OpenMetadata connectivity with the shared `.env` settings.
2. Summarize glossary CSVs and live glossary state.
3. Provision or rebuild glossaries if the target taxonomy does not exist.
4. Run `schema_enrichment` first when DBT `Column Descriptions` are available.
5. Run `llm_schema_enrichment` for descriptions, tags, and glossary suggestions that need inference.
6. Use `silver_schema_batch` for unattended Silver-table cleanup and retry orchestration.
7. Run `thoughtspot_lineage` after warehouse tables and BI assets can be resolved.
8. Run `sharepoint_dsr_classification` when SharePoint documents need DSR discovery and OpenMetadata publishing.

## Common Commands

Summarize glossary CSV and live OpenMetadata glossary counts:

```bash
python -m glossary_enrichment --summarize
```

Summarize metric CSV and live OpenMetadata metric counts:

```bash
python -m metrics_enrichment --summarize
```

Provision metric CSVs:

```bash
python -m metrics_enrichment --provision --apply
```

Provision glossary CSVs:

```bash
python -m glossary_enrichment --provision --apply
```

Delete all current glossaries and import CSVs:

```bash
python -m glossary_enrichment --delete-all-glossaries --provision-after-delete --apply
```

Deterministic schema enrichment dry run:

```bash
python -m schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --output-json
```

Deterministic schema enrichment apply:

```bash
python -m schema_enrichment --all --apply --concurrency 8
```

LLM schema enrichment dry run:

```bash
python -m llm_schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --output-json
```

LLM schema enrichment apply without creating new taxonomy:

```bash
python -m llm_schema_enrichment --all --apply --no-create-missing --concurrency 8
```

SharePoint DSR local detector dry run:

```bash
python -m sharepoint_dsr_classification --local-only --max-documents 10 --output-json
```

SharePoint DSR apply and publish:

```bash
python -m sharepoint_dsr_classification --apply --concurrency 8
```

Silver enrichment dry run:

```bash
python -m silver_schema_batch --tables "Redshift.dev.silver.*" --concurrency 4 --max-retries 2 --output-json
```

Unattended Silver enrichment apply:

```bash
python -m silver_schema_batch --tables "Redshift.dev.silver.*" --apply --concurrency 4 --max-retries 2 --output-json
```

Resume an interrupted Silver batch:

```bash
python -m silver_schema_batch --tables "Redshift.dev.silver.*" --apply --resume --concurrency 4 --max-retries 2 --output-json
```

ThoughtSpot lineage dry run:

```bash
python -m thoughtspot_lineage --liveboard-ids <liveboard-guid> --output-json
```

ThoughtSpot lineage apply:

```bash
python -m thoughtspot_lineage --all --apply --concurrency 4 --db-service-prefix Redshift
```

## Safety Notes

- Most modules default to dry-run. Add `--apply` only after reviewing dry-run output.
- Glossary deletion commands use recursive hard delete in OpenMetadata. Prefer `--summarize` and single-glossary rebuilds before using `--delete-all-glossaries --apply`.
- `silver_schema_batch` intentionally removes Data Product mappings unless `--keep-data-products` is set.
- LLM enrichment can create missing glossary terms and tags unless disabled with `--no-create-missing`; the Silver batch disables missing taxonomy creation by default.
- Logs and audit files are operational artifacts. Review them before reruns instead of deleting them blindly.

## Logs And Audit Files

Common artifact locations:

| Module | Key Artifacts |
| --- | --- |
| `schema_enrichment` | `logs/schema_enrichment_audit.jsonl`, `logs/schema_enrichment_tables.log` |
| `llm_schema_enrichment` | `logs/llm_schema_enrichment_audit.jsonl`, `logs/llm_schema_enrichment_tables.log` |
| `sharepoint_dsr_classification` | `logs/sharepoint_dsr_audit.jsonl`, `logs/sharepoint_dsr_documents.log`, `logs/sharepoint_dsr_results.jsonl` |
| `silver_schema_batch` | `logs/silver_schema_batch_checkpoint.json`, `logs/silver_schema_batch_heartbeat.json`, `logs/silver_schema_batch_final_summary.json` |
| `thoughtspot_lineage` | `logs/thoughtspot_lineage_audit.jsonl`, `logs/thoughtspot_lineage_liveboards.log`, `logs/thoughtspot_lineage_plan.json` |

## Development

Run tests:

```bash
python -m pytest
```

Run a focused test file:

```bash
python -m pytest tests/test_glossary_enrichment.py
```

Before changing behavior, inspect the module README, `__main__.py`, settings,
runner, and tests for that module. The CLI entrypoints are deliberately thin;
most behavior lives in `runner.py`, service/client wrappers, planners, patchers,
and model dataclasses.

For future Codex-assisted development, use the repo skill at
[skills/openmetadata-enrichment/SKILL.md](skills/openmetadata-enrichment/SKILL.md).

## Module Docs

- [schema_enrichment/README.md](schema_enrichment/README.md)
- [glossary_enrichment/README.md](glossary_enrichment/README.md)
- [llm_schema_enrichment/README.md](llm_schema_enrichment/README.md)
- [sharepoint_dsr_classification/README.md](sharepoint_dsr_classification/README.md)
- [silver_schema_batch/README.md](silver_schema_batch/README.md)
- [thoughtspot_lineage/README.md](thoughtspot_lineage/README.md)
