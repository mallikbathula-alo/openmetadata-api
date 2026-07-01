"""Tests for the standalone schema enrichment package."""

from schema_enrichment.glossary import GlossaryCatalog
from schema_enrichment.markdown_parser import extract_column_docs
from schema_enrichment.models import GlossaryTerm
from schema_enrichment.planner import SchemaEnrichmentPlanner
from schema_enrichment.runner import SchemaEnrichmentRunner
from schema_enrichment.settings import SchemaEnrichmentSettings


def test_extract_column_docs_from_dbt_markdown_table():
    description = """
# model docs

## Column Descriptions

| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| **Customer** | | |
| user_email | VARCHAR | Customer email address |
| order_value | DECIMAL | Order subtotal price |

## Usage Notes
"""
    docs = extract_column_docs(description)
    assert [doc.name for doc in docs] == ["user_email", "order_value"]
    assert docs[0].data_type == "VARCHAR"
    assert docs[0].section == "Customer"


def test_planner_prioritizes_column_docs_and_adds_existing_terms_and_tags():
    settings = SchemaEnrichmentSettings(
        min_glossary_score=0.72,
        tag_rules={
            "PII.Sensitive": {"patterns": [r"\bemail\b"], "glossary_prefixes": []},
            "Domain.Customer360": {"patterns": [], "glossary_prefixes": ["Customer360."]},
        },
    )
    catalog = GlossaryCatalog(
        [
            GlossaryTerm(fqn="Customer360.Customer", name="Customer", display_name="Customer", glossary_fqn="Customer360"),
            GlossaryTerm(fqn="Revenue_Metrics.Revenue", name="Revenue", glossary_fqn="Revenue_Metrics"),
        ]
    )
    planner = SchemaEnrichmentPlanner(catalog, {"PII.Sensitive", "Domain.Customer360"}, settings)
    table = {
        "fullyQualifiedName": "svc.db.schema.orders",
        "description": """
## Column Descriptions
| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| user_email | VARCHAR | Customer email address |
| conversion_revenue | DECIMAL | Net revenue from conversion |
""",
        "columns": [
            {"name": "user_email", "dataType": "STRING"},
            {"name": "conversion_revenue", "dataType": "DECIMAL", "tags": []},
        ],
    }

    plan = planner.plan_table(table)

    assert plan.parsed_columns == 2
    assert plan.matched_columns == 2
    assert any(op["path"] == "/columns/0/description" for op in plan.operations)
    assert any(op["path"] == "/columns/0/dataTypeDisplay" for op in plan.operations)
    assert any("Customer360.Customer" in str(op) for op in plan.operations)
    assert any("PII.Sensitive" in str(op) for op in plan.operations)
    assert any("Revenue_Metrics.Revenue" in str(op) for op in plan.operations)


class FakeOpenMetadata:
    def __init__(self, tables):
        self.tables = tables
        self.patched = []

    def close(self):
        pass

    def load_live_glossary_catalog(self):
        return GlossaryCatalog()

    def load_live_tags(self):
        return set()

    def list_tables(self):
        return iter(self.tables)

    def get_table(self, table_fqn):
        for table in self.tables:
            if table["fullyQualifiedName"] == table_fqn:
                return table
        return None

    def patch_table(self, table_fqn, operations):
        self.patched.append((table_fqn, operations))


def test_runner_writes_audit_and_skips_completed_table(tmp_path):
    table = {
        "fullyQualifiedName": "svc.db.schema.orders",
        "description": """
## Column Descriptions
| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| order_id | BIGINT | Shopify order ID |
""",
        "columns": [{"name": "order_id", "dataType": "INT"}],
    }
    audit_file = tmp_path / "audit.jsonl"
    settings = SchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(audit_file),
        concurrency=2,
    )
    fake_om = FakeOpenMetadata([table])

    first = SchemaEnrichmentRunner(settings, fake_om).run(table_fqns=["svc.db.schema.orders"])
    second = SchemaEnrichmentRunner(settings, fake_om).run(table_fqns=["svc.db.schema.orders"])

    assert first.tables_patched == 1
    assert second.tables_patched == 0
    assert second.tables_skipped_audit == 1
    assert audit_file.exists()


def test_runner_writes_table_progress_log(tmp_path):
    table = {
        "fullyQualifiedName": "svc.db.schema.orders",
        "description": """
## Column Descriptions
| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| order_id | BIGINT | Shopify order ID |
""",
        "columns": [{"name": "order_id", "dataType": "INT"}],
    }
    progress_file = tmp_path / "tables.log"
    settings = SchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(progress_file),
    )

    summary = SchemaEnrichmentRunner(settings, FakeOpenMetadata([table])).run(table_fqns=["svc.db.schema.orders"])

    content = progress_file.read_text()
    assert summary.tables_patched == 1
    assert "Table name: svc.db.schema.orders" in content
    assert "    - Parsed columns: 1" in content
    assert "    - Matched columns: 1" in content
    assert "    - Operations applied: 2" in content
    assert "    - Errors: 0" in content


def test_runner_expands_glob_table_fqns(tmp_path):
    silver_table = {
        "fullyQualifiedName": "Redshift.dev.silver.sil_aftership_tracking",
        "description": """
## Column Descriptions
| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| tracking_id | VARCHAR | Aftership tracking identifier |
""",
        "columns": [{"name": "tracking_id", "dataType": "STRING"}],
    }
    gold_table = {
        "fullyQualifiedName": "Redshift.dev.gold.dim_customer",
        "description": """
## Column Descriptions
| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| customer_id | VARCHAR | Customer identifier |
""",
        "columns": [{"name": "customer_id", "dataType": "STRING"}],
    }
    settings = SchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "tables.log"),
    )
    fake_om = FakeOpenMetadata([silver_table, gold_table])

    summary = SchemaEnrichmentRunner(settings, fake_om).run(table_fqns=["Redshift.dev.silver.*"])

    assert summary.tables_seen == 1
    assert summary.tables_patched == 1
    assert fake_om.patched[0][0] == "Redshift.dev.silver.sil_aftership_tracking"


def test_runner_treats_missing_exact_table_as_prefix_selector(tmp_path):
    silver_table = {
        "fullyQualifiedName": "Redshift.dev.silver.sil_aftership_tracking",
        "description": """
## Column Descriptions
| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| tracking_id | VARCHAR | Aftership tracking identifier |
""",
        "columns": [{"name": "tracking_id", "dataType": "STRING"}],
    }
    gold_table = {
        "fullyQualifiedName": "Redshift.dev.gold.dim_customer",
        "description": """
## Column Descriptions
| Column Name | Data Type | Description |
|-------------|-----------|-------------|
| customer_id | VARCHAR | Customer identifier |
""",
        "columns": [{"name": "customer_id", "dataType": "STRING"}],
    }
    settings = SchemaEnrichmentSettings(
        dry_run=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        table_progress_log_file=str(tmp_path / "tables.log"),
    )
    fake_om = FakeOpenMetadata([silver_table, gold_table])

    summary = SchemaEnrichmentRunner(settings, fake_om).run(table_fqns=["Redshift.dev.silver"])

    assert summary.tables_seen == 1
    assert summary.tables_patched == 1
    assert fake_om.patched[0][0] == "Redshift.dev.silver.sil_aftership_tracking"
