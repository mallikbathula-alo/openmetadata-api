# SharePoint DSR Classification

Classifies SharePoint documents for Data Subject Request discovery and publishes each document as a searchable OpenMetadata `Container` asset under a SharePoint storage service.

## What It Does

- Crawls configured SharePoint folders with Microsoft Graph.
- Supports PDF, Word, Excel, and PowerPoint files.
- Extracts bounded document text.
- Runs local sensitive-data detectors.
- Uses OpenAI for DSR classification unless `--local-only` is set.
- Publishes SharePoint documents into OpenMetadata as `Container` assets.
- Creates DSR tags and glossary terms as needed during `--apply`.
- Uses table-style concurrency: `--concurrency 8` means 8 documents in parallel.
- Writes audit, result, and progress logs.

## Required Env

Microsoft Graph app credentials:

```bash
MS_TENANT_ID=<tenant-id>
MS_CLIENT_ID=<app-client-id>
MS_CLIENT_SECRET=<app-client-secret>
```

OpenAI:

```bash
OPENAI_API_KEY=<key>
```

OpenMetadata uses the root `.env` values.

The default OpenAI model is `gpt-5.4-mini` to keep document classification cost lower for batch runs. Override it with `SHAREPOINT_DSR_OPENAI_MODEL` or `openai_model` in the config.

## Config

Default config:

```bash
config/sharepoint_dsr_classification.json
```

Update `targets` with the SharePoint sites, document libraries, and folders to scan.

## Run

Dry run:

```bash
python -m sharepoint_dsr_classification --max-documents 10 --output-json
```

Dry run matching SharePoint document paths:

```bash
python -m sharepoint_dsr_classification --document-glob "Shared Documents/Reports/*.docx" --output-json
```

Local detectors only:

```bash
python -m sharepoint_dsr_classification --local-only --max-documents 10
```

Apply and publish to OpenMetadata:

```bash
python -m sharepoint_dsr_classification --apply --concurrency 8
```

Classify but do not publish:

```bash
python -m sharepoint_dsr_classification --apply --no-publish
```

`--document-glob` can be repeated or comma-separated. It matches the crawled
document path, file name, or SharePoint URL.

## Logs

Audit:

```bash
logs/sharepoint_dsr_audit.jsonl
```

Human-readable per-document log:

```bash
logs/sharepoint_dsr_documents.log
```

JSONL results:

```bash
logs/sharepoint_dsr_results.jsonl
```
