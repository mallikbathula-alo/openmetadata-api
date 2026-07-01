# OpenMetadata Enrichment Modules

This repository contains focused OpenMetadata enrichment and cataloging modules:

- `schema_enrichment`: deterministic DBT documentation to Schema tab enrichment.
- `glossary_enrichment`: standalone OpenMetadata glossary CSV import/delete/rebuild.
- `llm_schema_enrichment`: OpenAI-assisted glossary/tag enrichment.
- `sharepoint_dsr_classification`: SharePoint document DSR classification and OM publishing.
- `silver_schema_batch`: unattended Silver table cleanup, enrichment, checkpoint/resume, verification, and retry orchestration.
- `thoughtspot_lineage`: ThoughtSpot Liveboard to OpenMetadata BI lineage ingestion.

Shared OpenMetadata API plumbing lives in `src/`.

The retail personal-data tag bootstrap catalog lives at
`config/retail_personal_data_tags.json` and is used by LLM schema enrichment as
curated candidate tags for detailed personal data, sensitive personal data,
credentials, PCI data, and retail customer data.

## Setup

```bash
pip install -r requirements.txt
```

Configure `.env`:

```bash
SDM_PROXY_BASE_URL=https://catalog.dev.alodata.systems
OM_SERVER_URL=https://catalog.dev.alodata.systems/api
OM_JWT_TOKEN=<openmetadata-jwt-token>
SDM_HTTP_PROXY=
SDM_SSL_VERIFY=true
```

For LLM enrichment:

```bash
OPENAI_API_KEY=<openai-api-key>
```

For SharePoint DSR classification:

```bash
MS_TENANT_ID=<azure-tenant-id>
MS_CLIENT_ID=<azure-app-client-id>
MS_CLIENT_SECRET=<azure-app-client-secret>
```

For ThoughtSpot lineage:

```bash
TS_HOST=https://your-thoughtspot-host
TS_API_TOKEN=<thoughtspot-bearer-token>
TS_VERIFY_SSL=true
TS_SERVICE_NAME=ThoughtSpot
```

## Modules

Read the module docs:

- [schema_enrichment/README.md](schema_enrichment/README.md)
- [glossary_enrichment/README.md](glossary_enrichment/README.md)
- [llm_schema_enrichment/README.md](llm_schema_enrichment/README.md)
- [sharepoint_dsr_classification/README.md](sharepoint_dsr_classification/README.md)
- [silver_schema_batch/README.md](silver_schema_batch/README.md)
- [thoughtspot_lineage/README.md](thoughtspot_lineage/README.md)

## Common Commands

Deterministic dry run:

```bash
python -m schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --output-json
```

Provision glossary CSVs:

```bash
python -m glossary_enrichment --provision --apply
```

Delete all current glossaries and import CSVs:

```bash
python -m glossary_enrichment --delete-all-glossaries --provision-after-delete --apply
```

Deterministic apply:

```bash
python -m schema_enrichment --all --apply --concurrency 8
```

LLM dry run:

```bash
python -m llm_schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --output-json
```

LLM apply:

```bash
python -m llm_schema_enrichment --all --apply --concurrency 8
```

SharePoint DSR dry run:

```bash
python -m sharepoint_dsr_classification --max-documents 10 --output-json
```

SharePoint DSR apply:

```bash
python -m sharepoint_dsr_classification --apply --concurrency 8
```

Unattended Silver enrichment apply:

```bash
python -m silver_schema_batch --tables "Redshift.dev.silver.*" --apply --concurrency 4 --max-retries 2
```

Resume an interrupted Silver batch:

```bash
python -m silver_schema_batch --tables "Redshift.dev.silver.*" --apply --resume --concurrency 4 --max-retries 2
```

ThoughtSpot lineage dry run:

```bash
python -m thoughtspot_lineage --liveboard-ids <liveboard-guid> --output-json
```

ThoughtSpot lineage apply:

```bash
python -m thoughtspot_lineage --all --apply --concurrency 4 --db-service-prefix Redshift
```
