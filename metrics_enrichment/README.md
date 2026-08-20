# Metrics Enrichment

Standalone OpenMetadata metric management from local CSV files.

## What It Does

- Reads local metric CSV files from `~/Downloads/metrics` by default.
- Summarizes local CSV metric definitions and live OpenMetadata metrics.
- Creates missing OpenMetadata metrics from CSV definitions.
- Defaults to dry-run for write operations.

## CSV Format

Use CSV columns like:

- `name*` (or `name`) (required)
- `displayName`
- `description`
- `metricType`
- `expression` (or `metricExpression`)

## Config

Default config:

```bash
config/metrics_enrichment.json
```

Environment overrides:

- `METRICS_ENRICH_CONFIG`
- `METRICS_ENRICH_CSV_DIR`
- `METRICS_ENRICH_DRY_RUN`

## Run

Summarize local CSV and live OpenMetadata metric counts by metric type:

```bash
python -m metrics_enrichment --summarize
```

Provision missing metrics from CSV:

```bash
python -m metrics_enrichment --provision --apply
```

Without `--apply`, write operations are dry runs.
