# Silver Schema Batch

Runs the Silver table enrichment workflow without manual intervention.

The module:

- discovers tables from exact, prefix, or glob FQNs such as `Redshift.dev.silver.*`
- writes a baseline scan for missing table descriptions, missing column descriptions, duplicate normalized column names, and Data Product mappings
- removes Data Product mappings before enrichment when `--apply` is used
- runs `llm_schema_enrichment` with the existing taxonomy only by default
- verifies OpenMetadata readback after each pass
- retries only tables that still have blank column descriptions
- writes checkpoint and heartbeat files while it runs
- resumes from the latest residual table list with `--resume`
- quarantines tables that repeatedly fail so the rest of the batch can continue
- exits with status `0` only when final verification has no missing column descriptions, no Data Product mappings, and no quarantined tables

## Dry Run

```bash
python -m silver_schema_batch \
  --tables "Redshift.dev.silver.*" \
  --concurrency 4 \
  --max-retries 2 \
  --output-json
```

## Apply In Background

```bash
nohup python -m silver_schema_batch \
  --tables "Redshift.dev.silver.*" \
  --apply \
  --concurrency 4 \
  --max-retries 2 \
  --output-json \
  > logs/silver_schema_batch.out 2>&1 &

echo $! > logs/silver_schema_batch.pid
```

If the process dies or exits non-zero, resume it:

```bash
nohup python -m silver_schema_batch \
  --tables "Redshift.dev.silver.*" \
  --apply \
  --resume \
  --concurrency 4 \
  --max-retries 2 \
  --output-json \
  > logs/silver_schema_batch_resume.out 2>&1 &

echo $! > logs/silver_schema_batch.pid
```

Monitor:

```bash
tail -f logs/silver_schema_batch.out
```

Check if it is still running:

```bash
ps -p "$(cat logs/silver_schema_batch.pid)"
```

Check the current phase:

```bash
cat logs/silver_schema_batch_heartbeat.json
cat logs/silver_schema_batch_checkpoint.json
```

The final summary includes `diagnosis.findings` and `diagnosis.next_command`.
Use that generated command when the batch exits non-zero.

## Key Options

- `--tables`: comma-separated exact, prefix, or glob table FQNs.
- `--table-file`: file with one exact, prefix, or glob table FQN per line.
- `--apply`: applies Data Product cleanup and enrichment patches. Without this, the run is dry-run.
- `--concurrency`: number of tables processed in parallel by `llm_schema_enrichment`.
- `--max-retries`: residual retry count after the first enrichment pass.
- `--resume`: resume from checkpoint and residual artifacts.
- `--operation-retries`: retry count for failed OM/OpenAI phases.
- `--retry-backoff-seconds`: base backoff between operation retries.
- `--heartbeat-interval-seconds`: interval for rewriting the heartbeat file.
- `--quarantine-after-attempts`: number of table-level enrichment errors before a table is quarantined. Use `0` to disable.
- `--keep-data-products`: skip Data Product mapping removal.
- `--allow-create-missing`: allow LLM enrichment to create missing tags/glossary terms. By default this is disabled.
- `--respect-audit`: let `llm_schema_enrichment` skip previously completed audit entries.
- `--log-prefix`: artifact prefix. Default: `logs/silver_schema_batch`.

## Failure Behavior

If the batch fails midway, already-applied OM changes remain in OM. A resumed
run reads live OM state again, so completed Data Product removals and populated
column descriptions are not repeated.

The batch writes:

- `checkpoint.json`: last completed/running phase and resume target files
- `checkpoint_history.jsonl`: checkpoint event history
- `heartbeat.json`: current phase and last update time
- `quarantine.json` / `quarantine.tsv`: tables skipped after repeated table-level errors
- `fatal_error.txt`: traceback when a fatal exception interrupts the batch

When `--resume` is used:

- a clean completed run returns the previous final summary without rerunning
- an interrupted enrichment phase resumes from that attempt's target file
- a completed failed pass resumes from the latest residual table file
- quarantined tables stay quarantined unless the quarantine files are removed or a new `--log-prefix` is used

## Artifacts

With the default `--log-prefix`, the module writes:

- `logs/silver_schema_batch_tables.txt`
- `logs/silver_schema_batch_checkpoint.json`
- `logs/silver_schema_batch_checkpoint_history.jsonl`
- `logs/silver_schema_batch_heartbeat.json`
- `logs/silver_schema_batch_baseline_summary.json`
- `logs/silver_schema_batch_baseline_missing_column_descriptions.tsv`
- `logs/silver_schema_batch_baseline_data_products.tsv`
- `logs/silver_schema_batch_baseline_duplicate_columns.tsv`
- `logs/silver_schema_batch_data_product_removal.jsonl`
- `logs/silver_schema_batch_attempt_<n>_summary.json`
- `logs/silver_schema_batch_attempt_<n>_targets.txt`
- `logs/silver_schema_batch_attempt_<n>_residual_tables.txt`
- `logs/silver_schema_batch_quarantine.json`
- `logs/silver_schema_batch_quarantine.tsv`
- `logs/silver_schema_batch_fatal_error.txt`
- `logs/silver_schema_batch_final_summary.json`
- `logs/silver_schema_batch_llm_apply_audit.jsonl`
- `logs/silver_schema_batch_llm_apply_tables.log`
