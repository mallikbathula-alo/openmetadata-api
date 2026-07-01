# LLM Schema Enrichment

OpenAI-assisted OpenMetadata enrichment for descriptions, glossary terms, and classification tags.

## What It Does

- Reads table schema, DBT docs imported into OpenMetadata descriptions, SQL/query snippets when present, existing labels, and table context.
- Sends compact table context to OpenAI.
- Asks for structured table and column descriptions plus glossary/tag recommendations.
- Prefers existing OpenMetadata glossary terms and tags.
- Provides a retail personal-data bootstrap catalog from `config/retail_personal_data_tags.json` so common personal data, credential, PCI, and retail customer data tags can be recommended and created consistently.
- Can create missing glossary terms, tags, and tag classifications during `--apply`.
- Runs tables in parallel when `--concurrency` is greater than `1`.
- Writes audit and per-table progress logs.

This module does not update column data types. Run `schema_enrichment` first if you want deterministic DBT `Column Descriptions` parsing before LLM inference.

## Required Env

```bash
OPENAI_API_KEY=<key>
```

OpenMetadata connection still uses the root `.env` values, including:

```bash
SDM_PROXY_BASE_URL=https://catalog.dev.alodata.systems
OM_JWT_TOKEN=<token>
```

## Config

Default config:

```bash
config/llm_schema_enrichment.json
```

Important defaults:

```json
{
  "openai_model": "gpt-5.1",
  "bootstrap_tag_catalog_file": "config/retail_personal_data_tags.json",
  "dry_run": true,
  "concurrency": 4,
  "create_missing_glossary_terms": true,
  "create_missing_tags": true,
  "audit_file": "logs/llm_schema_enrichment_audit.jsonl",
  "table_progress_log_file": "logs/llm_schema_enrichment_tables.log"
}
```

## Run

Dry-run one table:

```bash
python -m llm_schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --output-json
```

Dry-run all tables matching a glob FQN:

```bash
python -m llm_schema_enrichment --tables "Redshift.dev.silver.*" --output-json
```

Dry-run all tables under an FQN prefix:

```bash
python -m llm_schema_enrichment --tables Redshift.dev.silver --output-json
```

Apply one table:

```bash
python -m llm_schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --apply
```

Run all tables with 8 tables in parallel:

```bash
python -m llm_schema_enrichment --all --apply --concurrency 8
```

Use a different model:

```bash
python -m llm_schema_enrichment --all --model gpt-5.1 --apply
```

Disable creation of missing tags/glossary terms:

```bash
python -m llm_schema_enrichment --all --apply --no-create-missing
```

Skip description updates:

```bash
python -m llm_schema_enrichment --all --apply --skip-description-updates
```

Overwrite existing descriptions:

```bash
python -m llm_schema_enrichment --all --apply --overwrite-descriptions
```

`--tables` accepts comma-separated exact FQNs and glob patterns. For example,
`Redshift.dev.silver.*` expands to every table whose full OpenMetadata FQN
matches that pattern. A non-table prefix such as `Redshift.dev.silver` also
expands to every table below that prefix.

## Audit And Logs

Audit file:

```bash
logs/llm_schema_enrichment_audit.jsonl
```

Progress log:

```bash
logs/llm_schema_enrichment_tables.log
```

The audit file is used to skip successfully processed tables in later runs. A table is rerun if its source schema context or relevant LLM config changes.

Force rerun completed tables:

```bash
python -m llm_schema_enrichment --all --apply --rerun-completed
```
