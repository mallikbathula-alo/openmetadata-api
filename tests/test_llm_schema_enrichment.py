"""Tests for LLM-assisted schema enrichment."""

from schema_enrichment.glossary import GlossaryCatalog, GlossaryTerm

from llm_schema_enrichment.context import build_table_context
from llm_schema_enrichment.models import LLMColumnAction, LLMGlossaryAction, LLMTableAction, LLMTableResult, LLMTagAction
from llm_schema_enrichment.openai_client import OpenAILLMClient
from llm_schema_enrichment.patcher import LLMSchemaPatcher
from llm_schema_enrichment.runner import LLMSchemaEnrichmentRunner
from llm_schema_enrichment.settings import LLMSchemaEnrichmentSettings
from llm_schema_enrichment.tag_catalog import load_bootstrap_tags


class FakeOpenMetadata:
    def __init__(self, tables):
        self.tables = tables
        self.patched = []
        self.client = object()

    def close(self):
        pass

    def load_live_glossary_catalog(self):
        return GlossaryCatalog([GlossaryTerm(fqn="Ecommerce.Order", name="Order", glossary_fqn="Ecommerce")])

    def load_live_tags(self):
        return {"Domain.Marketing", "RetailPersonalData.Email"}

    def list_tables(self):
        return iter(self.tables)

    def get_table(self, table_fqn):
        for table in self.tables:
            if table["fullyQualifiedName"] == table_fqn:
                return table
        return None

    def get_table_lineage(self, table_fqn):
        return None

    def patch_table(self, table_fqn, operations):
        self.patched.append((table_fqn, operations))


class FakeLLMClient:
    def close(self):
        pass

    def enrich_table(self, context):
        return LLMTableResult(
            table_fqn=context["table"]["fqn"],
            columns=[
                LLMColumnAction(
                    name="order_id",
                    glossary_terms=[
                        LLMGlossaryAction(
                            fqn="Ecommerce.Order",
                            confidence=0.95,
                            reason="order identifier",
                        )
                    ],
                    tags=[
                        LLMTagAction(
                            fqn="Domain.Marketing",
                            confidence=0.8,
                            reason="marketing attribution table",
                        )
                    ],
                )
            ],
        )


class FakeDescriptionLLMClient:
    def close(self):
        pass

    def enrich_table(self, context):
        return LLMTableResult(
            table_fqn=context["table"]["fqn"],
            table=LLMTableAction(description="Daily order events sourced from Shopify."),
            columns=[
                LLMColumnAction(
                    name="order_id",
                    description="Unique Shopify order identifier.",
                )
            ],
        )


class EmptyLLMClient:
    def close(self):
        pass

    def enrich_table(self, context):
        return LLMTableResult(table_fqn=context["table"]["fqn"])


class ChunkRecordingLLMClient:
    def __init__(self):
        self.chunks = []

    def close(self):
        pass

    def enrich_table(self, context):
        self.chunks.append(context.get("column_chunk"))
        return LLMTableResult(
            table_fqn=context["table"]["fqn"],
            columns=[
                LLMColumnAction(name=column["name"], description=f"{column['name']} description")
                for column in context["columns"]
            ],
        )


class FakeProvisioner:
    def ensure_glossary_term_exists(self, fqn, **kwargs):
        raise AssertionError(f"unexpected glossary provisioning for {fqn}")

    def ensure_tag_exists(self, fqn, **kwargs):
        raise AssertionError(f"unexpected tag provisioning for {fqn}")


def test_llm_runner_patches_existing_glossary_and_tag(tmp_path):
    table = {
        "fullyQualifiedName": "svc.db.schema.orders",
        "name": "orders",
        "description": "Marketing order events",
        "columns": [{"name": "order_id", "dataType": "BIGINT", "description": "Shopify order ID"}],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = FakeOpenMetadata([table])

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, FakeLLMClient()).run(table_fqns=["svc.db.schema.orders"])

    assert summary["tables_patched"] == 1
    assert summary["columns_matched"] == 1
    assert summary["operations_planned"] == 1
    assert "Ecommerce.Order" in str(fake_om.patched)
    assert "Domain.Marketing" in str(fake_om.patched)
    assert "Table name: svc.db.schema.orders" in (tmp_path / "progress.log").read_text()


def test_llm_runner_expands_glob_table_fqns(tmp_path):
    silver_table = {
        "fullyQualifiedName": "Redshift.dev.silver.sil_orders",
        "name": "sil_orders",
        "description": "Silver order events",
        "columns": [{"name": "order_id", "dataType": "BIGINT", "description": "Shopify order ID"}],
    }
    gold_table = {
        "fullyQualifiedName": "Redshift.dev.gold.dim_orders",
        "name": "dim_orders",
        "description": "Gold order dimension",
        "columns": [{"name": "order_id", "dataType": "BIGINT", "description": "Shopify order ID"}],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = FakeOpenMetadata([silver_table, gold_table])

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, FakeLLMClient()).run(
        table_fqns=["Redshift.dev.silver.*"]
    )

    assert summary["tables_seen"] == 1
    assert summary["tables_patched"] == 1
    assert fake_om.patched[0][0] == "Redshift.dev.silver.sil_orders"


def test_llm_runner_treats_missing_exact_table_as_prefix_selector(tmp_path):
    silver_table = {
        "fullyQualifiedName": "Redshift.dev.silver.sil_orders",
        "name": "sil_orders",
        "description": "Silver order events",
        "columns": [{"name": "order_id", "dataType": "BIGINT", "description": "Shopify order ID"}],
    }
    gold_table = {
        "fullyQualifiedName": "Redshift.dev.gold.dim_orders",
        "name": "dim_orders",
        "description": "Gold order dimension",
        "columns": [{"name": "order_id", "dataType": "BIGINT", "description": "Shopify order ID"}],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = FakeOpenMetadata([silver_table, gold_table])

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, FakeLLMClient()).run(
        table_fqns=["Redshift.dev.silver"]
    )

    assert summary["tables_seen"] == 1
    assert summary["tables_patched"] == 1
    assert fake_om.patched[0][0] == "Redshift.dev.silver.sil_orders"


def test_llm_runner_chunks_wide_tables(tmp_path):
    table = {
        "fullyQualifiedName": "svc.db.schema.wide",
        "name": "wide",
        "description": "Wide table",
        "columns": [{"name": f"col_{index}", "dataType": "VARCHAR", "description": ""} for index in range(5)],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        max_columns_per_llm_call=2,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = FakeOpenMetadata([table])
    fake_llm = ChunkRecordingLLMClient()

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, fake_llm).run(table_fqns=["svc.db.schema.wide"])

    assert [chunk["start"] for chunk in fake_llm.chunks] == [0, 2, 4]
    assert summary["columns_matched"] == 5
    assert summary["operations_planned"] == 5


def test_llm_context_includes_dbt_docs_and_sql_context():
    table = {
        "fullyQualifiedName": "svc.db.schema.orders",
        "name": "orders",
        "description": """
Orders model.

## Column Descriptions
| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| order_id | BIGINT | Shopify order ID |
""",
        "sourceSql": "select id as order_id from raw.shopify_orders",
        "columns": [{"name": "order_id", "dataType": "BIGINT", "description": ""}],
    }

    context = build_table_context(table, GlossaryCatalog(), set(), LLMSchemaEnrichmentSettings())

    assert "Column Descriptions" in context["table"]["dbt_docs"]
    assert "raw.shopify_orders" in context["table"]["sql_context"]
    assert context["columns"][0]["dbt_doc"]["description"] == "Shopify order ID"


def test_llm_context_includes_lineage_and_associated_assets():
    table = {
        "fullyQualifiedName": "svc.db.schema.orders",
        "name": "orders",
        "description": "Order table",
        "domains": [{"fullyQualifiedName": "Order"}],
        "dataProducts": [{"fullyQualifiedName": "Order360"}],
        "columns": [{"name": "order_id", "dataType": "BIGINT", "description": ""}],
        "_lineage": {
            "entity": {"id": "target-id"},
            "nodes": [
                {
                    "id": "up-id",
                    "type": "table",
                    "fullyQualifiedName": "svc.raw.shopify_orders",
                    "description": "Raw Shopify orders.",
                },
                {
                    "id": "down-id",
                    "type": "table",
                    "fullyQualifiedName": "svc.mart.order_summary",
                    "description": "Order summary mart.",
                },
            ],
            "upstreamEdges": [
                {
                    "fromEntity": "up-id",
                    "toEntity": "target-id",
                    "lineageDetails": {"sqlQuery": "select order_id from raw.shopify_orders"},
                }
            ],
            "downstreamEdges": [
                {
                    "fromEntity": "target-id",
                    "toEntity": "down-id",
                    "lineageDetails": {"sqlQuery": "select order_id from schema.orders"},
                }
            ],
        },
    }

    context = build_table_context(table, GlossaryCatalog(), set(), LLMSchemaEnrichmentSettings())

    assert context["table"]["domains"] == ["Order"]
    assert context["table"]["data_products"] == ["Order360"]
    assert context["table"]["lineage"]["upstream"][0]["fqn"] == "svc.raw.shopify_orders"
    assert context["table"]["lineage"]["downstream"][0]["fqn"] == "svc.mart.order_summary"
    assert "raw.shopify_orders" in context["table"]["lineage"]["sql_context"]


def test_llm_context_includes_sensitive_hints():
    table = {
        "fullyQualifiedName": "svc.db.schema.email_table",
        "name": "email_table",
        "description": "",
        "columns": [{"name": "email_encrypted", "dataType": "VARCHAR", "description": ""}],
    }

    context = build_table_context(table, GlossaryCatalog(), set(), LLMSchemaEnrichmentSettings())

    assert context["sensitivity_hints"] == [
        {
            "column": "email_encrypted",
            "tag_fqn": "RetailPersonalData.Email",
            "reason": "column name or description indicates an email address",
        }
    ]
    assert any(candidate["fqn"] == "RetailPersonalData.Email" for candidate in context["bootstrap_tag_candidates"])


def test_llm_context_falls_back_to_existing_sensitive_taxonomy_when_creation_disabled():
    table = {
        "fullyQualifiedName": "svc.db.schema.email_table",
        "name": "email_table",
        "description": "",
        "columns": [{"name": "email_encrypted", "dataType": "VARCHAR", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings(create_missing_tags=False)

    context = build_table_context(table, GlossaryCatalog(), {"DataSensitivity.PersonalData"}, settings)

    assert context["sensitivity_hints"] == [
        {
            "column": "email_encrypted",
            "tag_fqn": "DataSensitivity.PersonalData",
            "reason": "column name or description indicates an email address",
        }
    ]


def test_llm_context_does_not_tag_email_event_metadata_as_sensitive():
    table = {
        "fullyQualifiedName": "svc.db.schema.email_events",
        "name": "email_events",
        "description": "",
        "columns": [
            {"name": "email_send_time", "dataType": "TIMESTAMP", "description": ""},
            {"name": "email_subject", "dataType": "VARCHAR", "description": ""},
            {"name": "email_hard_bounce", "dataType": "BOOLEAN", "description": ""},
        ],
    }
    settings = LLMSchemaEnrichmentSettings(create_missing_tags=False)

    context = build_table_context(table, GlossaryCatalog(), {"DataSensitivity.PersonalData"}, settings)

    assert context["sensitivity_hints"] == []


def test_retail_personal_data_bootstrap_catalog_loads():
    tags = load_bootstrap_tags("config/retail_personal_data_tags.json")
    fqns = {tag.fqn for tag in tags}

    assert "RetailPersonalData.Email" in fqns
    assert "SensitivePII.SocialSecurityNumber" in fqns
    assert "AuthSecrets.PasswordCredential" in fqns
    assert "PCI.PrimaryAccountNumber" in fqns
    assert "RetailPersonalData.LoyaltyIdentifier" in fqns
    assert "RetailCustomerData.StoreVisit" in fqns


def test_openai_client_reports_invalid_json_with_finish_reason():
    client = OpenAILLMClient.__new__(OpenAILLMClient)
    response_data = {
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": "{\"table\":{\"description\":\"truncated"},
            }
        ]
    }

    try:
        client._parse_response_data(response_data, "svc.db.schema.large_table")
    except RuntimeError as exc:
        message = str(exc)
    else:
        raise AssertionError("expected invalid JSON error")

    assert "finish_reason=length" in message
    assert "response_chars=" in message
    assert "svc.db.schema.large_table" in message


def test_llm_patcher_deduplicates_repeated_labels():
    table = {
        "fullyQualifiedName": "svc.db.schema.customers",
        "columns": [{"name": "customer_id", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings()
    patcher = LLMSchemaPatcher(
        FakeProvisioner(),
        settings,
        existing_glossary_fqns=set(),
        existing_tag_fqns={"RetailPersonalData.CustomerIdentifier"},
    )

    operations, matched_columns = patcher.build_operations(
        table,
        LLMTableAction(),
        [
            LLMColumnAction(
                name="customer_id",
                tags=[
                    LLMTagAction(fqn="RetailPersonalData.CustomerIdentifier", confidence=0.95, reason="customer id"),
                    LLMTagAction(fqn="RetailPersonalData.CustomerIdentifier", confidence=0.93, reason="duplicate"),
                ],
            )
        ],
        dry_run=True,
    )

    assert matched_columns == 1
    assert str(operations).count("RetailPersonalData.CustomerIdentifier") == 1


def test_llm_patcher_updates_blank_duplicate_column_names():
    table = {
        "fullyQualifiedName": "svc.db.schema.delivery",
        "columns": [
            {"name": "offer_model", "description": ""},
            {"name": "Offer Model", "description": "DDP offer configuration."},
        ],
    }
    settings = LLMSchemaEnrichmentSettings()
    patcher = LLMSchemaPatcher(
        FakeProvisioner(),
        settings,
        existing_glossary_fqns=set(),
        existing_tag_fqns=set(),
    )

    operations, matched_columns = patcher.build_operations(
        table,
        LLMTableAction(),
        [LLMColumnAction(name="offer_model", description="Offer model used for delivery performance reporting.")],
        dry_run=True,
    )

    assert matched_columns == 1
    assert operations == [
        {
            "op": "add",
            "path": "/columns/0/description",
            "value": "Offer model used for delivery performance reporting.",
        }
    ]


def test_llm_patcher_respects_mutually_exclusive_classification():
    table = {
        "fullyQualifiedName": "svc.db.schema.customers",
        "columns": [{"name": "customer_id", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings(allow_new_mutually_exclusive_tags=True)
    patcher = LLMSchemaPatcher(
        FakeProvisioner(),
        settings,
        existing_glossary_fqns=set(),
        existing_tag_fqns={"PII.CustomerIdentifier", "PII.AccountIdentifier"},
    )

    operations, matched_columns = patcher.build_operations(
        table,
        LLMTableAction(),
        [
            LLMColumnAction(
                name="customer_id",
                tags=[
                    LLMTagAction(fqn="PII.CustomerIdentifier", confidence=0.80, reason="customer id"),
                    LLMTagAction(fqn="PII.AccountIdentifier", confidence=0.95, reason="account id"),
                ],
            )
        ],
        dry_run=True,
    )

    assert matched_columns == 1
    assert "PII.AccountIdentifier" in str(operations)
    assert "PII.CustomerIdentifier" not in str(operations)


def test_llm_patcher_skips_new_mutually_exclusive_tags_by_default():
    table = {
        "fullyQualifiedName": "svc.db.schema.customers",
        "columns": [{"name": "customer_id", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings(allow_new_mutually_exclusive_tags=False)
    patcher = LLMSchemaPatcher(
        FakeProvisioner(),
        settings,
        existing_glossary_fqns=set(),
        existing_tag_fqns={"PII.CustomerIdentifier"},
    )

    operations, matched_columns = patcher.build_operations(
        table,
        LLMTableAction(),
        [
            LLMColumnAction(
                name="customer_id",
                tags=[LLMTagAction(fqn="PII.CustomerIdentifier", confidence=0.95, reason="customer id")],
            )
        ],
        dry_run=True,
    )

    assert matched_columns == 0
    assert operations == []


def test_llm_patcher_skips_reserved_glossary_prefixes_by_default():
    table = {
        "fullyQualifiedName": "svc.db.schema.customers",
        "columns": [{"name": "email", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings(allow_new_mutually_exclusive_tags=False)
    patcher = LLMSchemaPatcher(
        FakeProvisioner(),
        settings,
        existing_glossary_fqns={"PII.Email"},
        existing_tag_fqns=set(),
    )

    operations, matched_columns = patcher.build_operations(
        table,
        LLMTableAction(),
        [
            LLMColumnAction(
                name="email",
                glossary_terms=[LLMGlossaryAction(fqn="PII.Email", confidence=0.95, reason="email")],
            )
        ],
        dry_run=True,
    )

    assert matched_columns == 0
    assert operations == []


def test_llm_patcher_skips_mutual_class_when_existing_label_present():
    table = {
        "fullyQualifiedName": "svc.db.schema.customers",
        "columns": [
            {
                "name": "customer_id",
                "description": "",
                "tags": [{"tagFQN": "PII.CustomerIdentifier"}],
            }
        ],
    }
    settings = LLMSchemaEnrichmentSettings()
    patcher = LLMSchemaPatcher(
        FakeProvisioner(),
        settings,
        existing_glossary_fqns=set(),
        existing_tag_fqns={"PII.CustomerIdentifier", "PII.AccountIdentifier"},
    )

    operations, matched_columns = patcher.build_operations(
        table,
        LLMTableAction(),
        [
            LLMColumnAction(
                name="customer_id",
                tags=[LLMTagAction(fqn="PII.AccountIdentifier", confidence=0.95, reason="account id")],
            )
        ],
        dry_run=True,
    )

    assert matched_columns == 0
    assert operations == []


def test_llm_runner_patches_table_and_column_descriptions(tmp_path):
    table = {
        "fullyQualifiedName": "svc.db.schema.orders",
        "name": "orders",
        "description": "",
        "columns": [{"name": "order_id", "dataType": "BIGINT", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = FakeOpenMetadata([table])

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, FakeDescriptionLLMClient()).run(
        table_fqns=["svc.db.schema.orders"]
    )

    operations = fake_om.patched[0][1]
    assert summary["tables_patched"] == 1
    assert {"op": "add", "path": "/description", "value": "Daily order events sourced from Shopify."} in operations
    assert {
        "op": "add",
        "path": "/columns/0/description",
        "value": "Unique Shopify order identifier.",
    } in operations


def test_llm_runner_falls_back_for_obvious_email_pii(tmp_path):
    table = {
        "fullyQualifiedName": "Redshift.dev.silver.sil_email_encrypted",
        "name": "sil_email_encrypted",
        "description": "",
        "columns": [{"name": "email_encrypted", "dataType": "VARCHAR", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = FakeOpenMetadata([table])

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, EmptyLLMClient()).run(
        table_fqns=["Redshift.dev.silver.sil_email_encrypted"]
    )

    operations = fake_om.patched[0][1]
    assert summary["tables_patched"] == 1
    assert {"op": "add", "path": "/description", "value": "sil_email_encrypted contains encrypted sensitive identifiers for downstream use."} in operations
    assert {
        "op": "add",
        "path": "/columns/0/description",
        "value": "Encrypted email address associated with the record.",
    } in operations
    assert "RetailPersonalData.Email" in str(operations)


def test_llm_runner_uses_existing_generic_sensitive_tag_when_detailed_tag_missing(tmp_path):
    class GenericSensitiveFakeOpenMetadata(FakeOpenMetadata):
        def load_live_tags(self):
            return {"DataSensitivity.PersonalData"}

    table = {
        "fullyQualifiedName": "Redshift.dev.silver.sil_email_encrypted",
        "name": "sil_email_encrypted",
        "description": "",
        "columns": [{"name": "email_encrypted", "dataType": "VARCHAR", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        create_missing_tags=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = GenericSensitiveFakeOpenMetadata([table])

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, EmptyLLMClient()).run(
        table_fqns=["Redshift.dev.silver.sil_email_encrypted"]
    )

    operations = fake_om.patched[0][1]
    assert summary["tables_patched"] == 1
    assert "DataSensitivity.PersonalData" in str(operations)
    assert "RetailPersonalData.Email" not in str(operations)


def test_llm_runner_fills_blank_descriptions_when_llm_omits_columns(tmp_path):
    table = {
        "fullyQualifiedName": "svc.db.schema.daily_metrics",
        "name": "daily_metrics",
        "description": "Daily channel performance metrics.",
        "columns": [
            {"name": "order_id", "dataType": "BIGINT", "description": ""},
            {"name": "revenue", "dataType": "DOUBLE", "description": ""},
            {"name": "fill_rate", "dataType": "DOUBLE", "description": ""},
            {"name": "existing_column", "dataType": "VARCHAR", "description": "Existing description."},
        ],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = FakeOpenMetadata([table])

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, EmptyLLMClient()).run(
        table_fqns=["svc.db.schema.daily_metrics"]
    )

    operations = fake_om.patched[0][1]
    assert summary["tables_patched"] == 1
    assert {"op": "add", "path": "/columns/0/description", "value": "order ID identifier associated with the daily metrics record."} in operations
    assert {"op": "add", "path": "/columns/1/description", "value": "revenue amount for the daily metrics record."} in operations
    assert {"op": "add", "path": "/columns/2/description", "value": "fill rate metric for the daily metrics record."} in operations
    assert "/columns/3/description" not in str(operations)


def test_llm_runner_can_disable_blank_description_fallback(tmp_path):
    table = {
        "fullyQualifiedName": "svc.db.schema.daily_metrics",
        "name": "daily_metrics",
        "description": "Daily channel performance metrics.",
        "columns": [{"name": "revenue", "dataType": "DOUBLE", "description": ""}],
    }
    settings = LLMSchemaEnrichmentSettings(
        dry_run=False,
        enable_blank_description_fallbacks=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "progress.log"),
    )
    fake_om = FakeOpenMetadata([table])

    summary = LLMSchemaEnrichmentRunner(settings, fake_om, EmptyLLMClient()).run(
        table_fqns=["svc.db.schema.daily_metrics"]
    )

    assert summary["tables_patched"] == 0
    assert fake_om.patched == []
