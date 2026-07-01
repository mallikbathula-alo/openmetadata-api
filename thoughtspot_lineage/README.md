# ThoughtSpot Lineage

Fresh REST-based module for ingesting ThoughtSpot Liveboard lineage into OpenMetadata.

It extracts ThoughtSpot Liveboard TML, finds referenced worksheets/data models, extracts upstream warehouse tables from those data models, resolves the matching OpenMetadata table FQNs, and creates lineage:

```text
OpenMetadata table -> ThoughtSpot dashboardDataModel -> ThoughtSpot dashboard
```

## Inputs

Configure `.env`:

```bash
TS_HOST=https://your-thoughtspot-host
TS_USER=<thoughtspot-service-account-username>
TS_PASSWORD=<thoughtspot-service-account-password>
TS_VERIFY_SSL=true
TS_SERVICE_NAME=ThoughtSpot

SDM_PROXY_BASE_URL=https://catalog.dev.alodata.systems
OM_SERVER_URL=https://catalog.dev.alodata.systems/api
OM_JWT_TOKEN=<openmetadata-jwt-token>
SDM_HTTP_PROXY=
SDM_SSL_VERIFY=true
```

`TS_SERVICE_NAME` is the OpenMetadata dashboard service name that will contain the ThoughtSpot dashboards and data models.

When `TS_USER` and `TS_PASSWORD` are present, the module mints a bearer token for the current process with `POST /api/rest/2.0/auth/token/full`. The generated token is kept in memory and used for `metadata/search` and `metadata/tml/export`.

If username/password are not present, the module can mint the token with trusted auth:

```bash
TS_USER=<thoughtspot-service-account-username>
TS_SECRET_KEY=<trusted-auth-secret-key>
```

If neither credential pair is present, the module falls back to `TS_API_TOKEN`.

For multi-org ThoughtSpot environments, set:

```bash
TS_ORG_ID=<thoughtspot-org-id>
```

Set table FQN prefixes in `config/thoughtspot_lineage.json` or by CLI. For your current Redshift catalog this is usually:

```json
{
  "db_service_prefixes": ["Redshift.dev", "Redshift"]
}
```

With a ThoughtSpot table reference like `Redshift-Dev-Connection.dev.silver.sil_product_dim`, the module will try `Redshift.dev.silver.sil_product_dim` in OpenMetadata.
With a ThoughtSpot SQL view reference like `silver.sil_product_dim`, the module will try `Redshift.dev.silver.sil_product_dim`.

If ThoughtSpot uses schema names like `analytics_gold` while OpenMetadata uses `gold`, configure aliases:

```json
{
  "schema_aliases": {
    "analytics_gold": "gold",
    "analytics_silver": "silver",
    "analytics_bronze": "bronze",
    "analytics_public": "public"
  }
}
```

## Dry Run

```bash
python -m thoughtspot_lineage --liveboard-ids <liveboard-guid> --output-json
```

Process all visible Liveboards without writing:

```bash
python -m thoughtspot_lineage --all --limit 10 --output-json
```

Process certified ThoughtSpot models by tag and infer their downstream Liveboards:

```bash
python -m thoughtspot_lineage --certified-models --output-json
```

This uses the ThoughtSpot tag label `Certified Model`. `Certify Model` is also accepted as an alias. To use another tag label:

```bash
python -m thoughtspot_lineage --model-tag "Certified Model" --output-json
```

## Apply

```bash
python -m thoughtspot_lineage --liveboard-ids <liveboard-guid> --apply
```

Run multiple Liveboards concurrently:

```bash
python -m thoughtspot_lineage --all --apply --concurrency 4
```

One worker processes one Liveboard at a time. Each worker may create or reuse the dashboard data models referenced by that Liveboard and then add lineage edges.

## Useful Flags

- `--db-service-prefix Redshift`: add an OpenMetadata table FQN prefix. Can be repeated.
- `--certified-models`: discover ThoughtSpot models tagged `Certified Model`, then build table -> model -> Liveboard lineage.
- `--model-tag "Certified Model"`: discover ThoughtSpot models by a specific tag label. Comma-separated labels are accepted.
- `--lineage-only`: do not create missing ThoughtSpot dashboard or dashboardDataModel assets; lineage is added only when assets already exist in OM.
- `--refresh-assets`: update existing ThoughtSpot dashboard/dataModel assets with PUT. Default is safer: create missing assets only.
- `--rerun-completed`: ignore audit success records.
- `--plan-file logs/thoughtspot_lineage_plan.json`: write source table candidates and matched/missing FQNs.

## Outputs

- `logs/thoughtspot_lineage_audit.jsonl`: append-only success/error audit used for resume.
- `logs/thoughtspot_lineage_liveboards.log`: readable per-Liveboard progress.
- `logs/thoughtspot_lineage_plan.json`: latest run plan, including missing table candidates.
