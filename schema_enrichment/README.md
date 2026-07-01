# Schema Enrichment

Deterministic OpenMetadata schema enrichment from DBT documentation already imported into table descriptions.

## What It Does

- Reads each table description.
- Finds the `Column Descriptions` markdown section.
- Copies parsed column descriptions and data types into the OpenMetadata Schema tab.
- Attaches existing glossary terms and tags using conservative rule-based matching.
- Runs tables in parallel when `--concurrency` is greater than `1`.
- Writes audit and per-table progress logs.

This module does not use an LLM.

## Config

Default config:

```bash
config/schema_enrichment.json
```

Important defaults:

```json
{
  "dry_run": true,
  "concurrency": 4,
  "audit_file": "logs/schema_enrichment_audit.jsonl",
  "table_progress_log_file": "logs/schema_enrichment_tables.log"
}
```

CSV glossary files are read from `glossary_csv_dir`, which defaults to
`~/Downloads/glossaries`, for matching only. Use `glossary_enrichment` to
create, rebuild, or delete OpenMetadata glossaries before running schema
enrichment.

## Run

Dry-run one table:

```bash
python -m schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --output-json
```

Dry-run all tables matching a glob FQN:

```bash
python -m schema_enrichment --tables "Redshift.dev.silver.*" --output-json
```

Dry-run all tables under an FQN prefix:

```bash
python -m schema_enrichment --tables Redshift.dev.silver --output-json
```

Apply one table:

```bash
python -m schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --apply
```

Run all tables with 8 tables in parallel:

```bash
python -m schema_enrichment --all --apply --concurrency 8
```

Run a subset:

```bash
python -m schema_enrichment --all --include-fqn Redshift.dev.gold --apply --concurrency 8
```

`--tables` accepts comma-separated exact FQNs and glob patterns. For example,
`Redshift.dev.silver.*` expands to every table whose full OpenMetadata FQN
matches that pattern. A non-table prefix such as `Redshift.dev.silver` also
expands to every table below that prefix.

## Audit And Logs

Audit file:

```bash
logs/schema_enrichment_audit.jsonl
```

Progress log:

```bash
logs/schema_enrichment_tables.log
```

The audit file is used to skip successfully processed tables in later runs. A table is rerun if its source documentation or relevant config changes.

Force rerun completed tables:

```bash
python -m schema_enrichment --all --apply --rerun-completed
```
