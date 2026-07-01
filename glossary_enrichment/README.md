# Glossary Enrichment

Standalone OpenMetadata glossary management from local CSV files.

## What It Does

- Reads local glossary CSV files from `~/Downloads/glossaries` by default.
- Creates missing OpenMetadata glossaries and glossary terms.
- Imports `Governance_Parents.csv` rows as first-level glossaries such as `Customer_Metrics`.
- Imports child rows directly under those glossaries, such as `Customer_Metrics.New_Customer`.
- Can rebuild one glossary.
- Can hard-delete all current glossaries with an explicit flag.

## Config

Default config:

```bash
config/glossary_enrichment.json
```

## Run

Summarize local CSV and live OpenMetadata glossary counts:

```bash
python -m glossary_enrichment --summarize
```

Provision missing glossary terms from CSV:

```bash
python -m glossary_enrichment --provision --apply
```

Rebuild one first-level glossary from CSV:

```bash
python -m glossary_enrichment --rebuild-glossary --glossary-name Customer_Metrics --apply
```

Delete every current glossary:

```bash
python -m glossary_enrichment --delete-all-glossaries --apply
```

Delete every current glossary and then import CSV terms:

```bash
python -m glossary_enrichment --delete-all-glossaries --provision-after-delete --apply
```

Without `--apply`, write operations are dry runs.
