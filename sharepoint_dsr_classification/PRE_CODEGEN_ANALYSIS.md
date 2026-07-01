# SharePoint DSR Classification - Pre-Codegen Analysis

This document captures the analysis and design direction agreed before creating the SharePoint DSR classification module.

## Requirement

Build a separate module that connects to internal SharePoint folders, collects document metadata, identifies document owners, inspects document contents, classifies sensitive information for Data Subject Request (DSR) discovery, and publishes the result into OpenMetadata.

Supported document types:

- PDF
- Word
- Excel
- PowerPoint

DSR means Data Subject Request. The classification output should be searchable in OpenMetadata as a catalog entry.

## OpenMetadata Modeling Decision

OpenMetadata does not expose a first-class top-level SharePoint data asset category in Explore alongside Databases and Governance in the current deployment model. Adding a new top-level Explore asset type would require OpenMetadata backend/frontend customization, which is not the right first step for this requirement.

The aligned approach is to represent SharePoint assets using native OpenMetadata storage concepts:

- Create or reuse a SharePoint `StorageService`.
- Publish each SharePoint file as a searchable OpenMetadata `Container`.
- Store SharePoint-specific metadata in container fields and extensions.
- Attach DSR tags and glossary terms to each container.

This keeps the assets searchable in OpenMetadata without custom UI/plugin work.

Recommended FQN pattern:

```text
sharepoint.<site>.<library>.<folder_path>.<document_name>
```

The implemented module uses a sanitized document path plus a stable suffix from the Microsoft Graph drive item ID to avoid collisions.

## Data Captured Per Document

Each SharePoint document catalog entry should capture:

- Document name
- SharePoint URL
- Site URL
- Document library / drive name
- Folder path
- Drive ID
- Drive item ID
- Source eTag
- File size
- File extension / format
- Created by
- Last modified by
- Document owner, derived from created by or modified by when available
- Last modified timestamp
- DSR classification
- Classification confidence
- Detected sensitive data categories
- Redacted evidence snippets
- DSR glossary terms
- DSR tags

Raw sensitive values should not be written to logs or OpenMetadata evidence fields.

## Classification Approach

Use a two-layer classification pipeline:

1. Deterministic local detectors
2. OpenAI-assisted DSR classification

Local detectors reduce LLM dependence and help ground the OpenAI prompt. They should find common sensitive patterns such as:

- Email addresses
- Phone numbers
- SSNs
- Credit card-like values
- Bank routing/account references
- Credentials, secrets, API keys, passwords, tokens
- Health or patient-related terms

OpenAI receives bounded context only:

- Document metadata
- Local detector findings
- Redacted evidence
- Limited extracted text
- Extraction errors, if any

The classifier should return structured JSON only. Evidence should be redacted or descriptive, not raw personal data.

## DSR Taxonomy

Initial classification categories:

- `NoPersonalData`
- `PersonalData`
- `SensitivePersonalData`
- `FinancialData`
- `HealthData`
- `EmployeeData`
- `CustomerData`
- `Credentials`
- `PCI`
- `HighRisk`

Recommended tags and glossary terms use the `DSR.<Name>` format. Missing tags and glossary terms may be created during `--apply`.

## OpenAI Usage

Use OpenAI for classification where local detectors alone are insufficient. To minimize token usage:

- Truncate extracted document text before sending it to the model.
- Send detector summaries and redacted snippets instead of raw full documents.
- Use structured JSON output.
- Keep prompts short and task-specific.
- Make the model configurable.

The default model is configured as `gpt-5.4-mini` for lower-cost batch document classification. Operators can override it in config or with `SHAREPOINT_DSR_OPENAI_MODEL`.

## Microsoft Graph Approach

Use Microsoft Graph client credentials to access SharePoint document libraries:

- `MS_TENANT_ID`
- `MS_CLIENT_ID`
- `MS_CLIENT_SECRET`

Crawler flow:

1. Resolve the configured SharePoint site URL.
2. Resolve the configured document library / drive.
3. Resolve the configured folder path.
4. Recursively list folder children.
5. Filter files by supported extension.
6. Download file content through Microsoft Graph.
7. Extract bounded text from supported document formats.

The module should support one or more configured SharePoint targets in a single run.

## OpenMetadata Publishing

Publishing should be gated behind `--apply`.

Dry-run behavior:

- Crawl documents.
- Extract text.
- Run local and OpenAI classification unless `--local-only` is set.
- Write logs/results.
- Do not create OpenMetadata services, containers, tags, or glossary terms.

Apply behavior:

- Ensure the SharePoint storage service exists.
- Ensure DSR tags and glossary terms exist.
- Create or update the OpenMetadata container for each SharePoint document.
- Attach DSR labels.
- Write successful audit records.

Classification-only behavior:

- `--no-publish` classifies and writes logs/results without OpenMetadata writes.
- `--local-only` avoids OpenAI and uses local detectors only.

## Concurrency

Concurrency should operate at document level:

```text
--concurrency 8 means 8 documents are processed in parallel.
```

Only one worker should act on a single document at a time.

Provisioning shared OpenMetadata assets such as DSR classifications, tags, glossaries, and glossary terms should be serialized or protected to avoid duplicate creation races.

## Audit And Logs

The module should maintain:

- Audit JSONL file to skip already completed documents in later runs.
- Human-readable per-document progress log.
- JSONL result file for downstream review.

Audit identity should include:

- Drive item ID
- eTag
- size
- settings hash

Per-document progress log format:

```text
Document: <path>
    - Owner: <owner>
    - Type: <PDF|DOCX|XLSX|PPTX>
    - DSR classification: <classification>
    - Confidence: <confidence>
    - OM entry: <created|updated|dry-run|skipped|error>
    - Errors: <count>
```

## Configuration

Use a dedicated config file:

```text
config/sharepoint_dsr_classification.json
```

Use `.env` for secrets and environment-specific values.

Important config values:

- SharePoint targets
- Allowed file extensions
- OpenAI model
- Max document text chars
- Max LLM chars
- Max evidence snippets
- Dry-run flag
- Concurrency
- OpenMetadata storage service name
- Default DSR glossary
- Default DSR classification
- Audit/log/result file paths

## Security Considerations

- Do not log raw sensitive values.
- Store redacted evidence only.
- Keep raw document contents in memory only.
- Use bounded extraction and prompt sizes.
- Keep OpenMetadata writes behind `--apply`.
- Use least-privilege Microsoft Graph application permissions where possible.

## Initial Implementation Scope

The first implementation should be a standalone module and should not modify the existing table enrichment modules except for shared docs and dependencies.

In scope:

- SharePoint crawling through Microsoft Graph
- Text extraction for supported document formats
- Local sensitive-data detectors
- OpenAI structured classification
- OpenMetadata StorageService and Container publishing
- DSR tag/glossary provisioning
- Concurrency
- Audit and progress logs
- README and config
- Unit tests for non-network behavior

Out of scope for the first implementation:

- Custom OpenMetadata top-level SharePoint Explore category
- Full SharePoint permission graph ingestion
- Delta sync
- Binary/image OCR
- Exact DSR workflow case management
- Human approval workflow before publishing

