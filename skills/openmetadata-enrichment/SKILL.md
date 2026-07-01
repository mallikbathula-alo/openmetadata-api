---
name: openmetadata-enrichment
description: Use when working in this OpenMetadata enrichment repo to add, debug, document, or run glossary CSV import, deterministic schema enrichment, LLM schema/tag enrichment, SharePoint DSR classification, Silver batch cleanup, ThoughtSpot lineage, or shared OpenMetadata client/provisioning code.
---

# OpenMetadata Enrichment

Use this skill as the repo playbook. Start from the module-specific README and
then inspect code in this order:

1. `README.md`
2. `<module>/README.md`
3. `<module>/__main__.py`
4. `<module>/settings.py`
5. `<module>/runner.py`
6. Service/client/planner/patcher files used by the runner
7. Matching tests under `tests/`

## Module Boundaries

- Use `glossary_enrichment` for OpenMetadata glossary CSV import, rebuild, delete, and summarize operations.
- Use `schema_enrichment` for deterministic DBT markdown parsing into OpenMetadata schema columns and conservative glossary/tag matching. Do not add LLM calls here.
- Use `llm_schema_enrichment` for OpenAI-assisted descriptions, glossary terms, tags, and missing taxonomy provisioning policy.
- Use `sharepoint_dsr_classification` for Microsoft Graph document crawling, local detectors, optional OpenAI DSR classification, and OpenMetadata container publishing.
- Use `silver_schema_batch` for unattended Silver-table cleanup, LLM enrichment orchestration, verification, checkpoint/resume, and quarantine behavior.
- Use `thoughtspot_lineage` for ThoughtSpot REST/TML extraction and OpenMetadata table-to-dashboard lineage.
- Use `src/` only for shared config, logging, HTTP, retry, proxy, and asset provisioning behavior.

## Safety Rules

- Preserve dry-run defaults. Require explicit `--apply` for OpenMetadata writes.
- Treat glossary hard delete, Data Product removal, taxonomy creation, and lineage writes as side-effecting operations that need dry-run or plan review first.
- Do not delete or rewrite existing logs/checkpoints unless the user explicitly asks. Silver batch resume depends on those artifacts.
- Keep environment secrets in `.env`; never document real tokens.
- Prefer existing settings/env override patterns before adding new flags.

## Common Code Patterns

- Keep CLI parsing in `__main__.py` thin. Put behavior in runners and service classes.
- Load settings from JSON first, then apply environment overrides.
- Use dataclasses in `models.py` for structured summaries and action records.
- Use OpenMetadata wrappers for API calls instead of calling `httpx` directly from runners.
- For table selection, preserve support for exact FQNs, prefix FQNs, and glob patterns where the module already supports them.
- For batch work, keep audit/progress files append-friendly and resumable.

## Validation

Run all tests after behavior changes:

```bash
python -m pytest
```

Run focused tests for narrow changes:

```bash
python -m pytest tests/test_glossary_enrichment.py
python -m pytest tests/test_schema_enrichment.py
python -m pytest tests/test_llm_schema_enrichment.py
python -m pytest tests/test_sharepoint_dsr_classification.py
python -m pytest tests/test_silver_schema_batch.py
python -m pytest tests/test_thoughtspot_lineage.py
```

For command-flow changes, run the relevant dry-run CLI with `--output-json` when
possible. Avoid `--apply` unless the user specifically wants live OpenMetadata
changes.

## Useful Commands

```bash
python -m glossary_enrichment --summarize
python -m schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --output-json
python -m llm_schema_enrichment --tables Redshift.dev.silver.sil_aftership_tracking --output-json
python -m sharepoint_dsr_classification --local-only --max-documents 10 --output-json
python -m silver_schema_batch --tables "Redshift.dev.silver.*" --concurrency 4 --max-retries 2 --output-json
python -m thoughtspot_lineage --liveboard-ids <liveboard-guid> --output-json
```

## Documentation Updates

When adding or changing behavior, update both the module README and the root
README if the change affects setup, module responsibilities, safety behavior,
configs, environment variables, or common run commands.
