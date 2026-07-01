"""Tests for the unattended Silver schema batch module."""

from __future__ import annotations

from copy import deepcopy

from silver_schema_batch.runner import SilverSchemaBatchRunner, SilverSchemaBatchSettings


class FakeResponse:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self.data = data or {}


class FakeClient:
    def __init__(self, om):
        self._om = om
        self.put_calls = []

    def put(self, path, json_data):
        self.put_calls.append((path, json_data))
        table_id = json_data["assets"][0]["id"]
        for table in self._om.tables.values():
            if table.get("id") == table_id:
                table["dataProducts"] = []
        return FakeResponse()

    def get(self, path):
        raise AssertionError(f"unexpected get call: {path}")


class FakeOpenMetadata:
    def __init__(self, tables):
        self.tables = {table["fullyQualifiedName"]: deepcopy(table) for table in tables}
        self.client = FakeClient(self)

    def close(self):
        pass

    def list_tables(self):
        return iter(deepcopy(list(self.tables.values())))

    def get_table(self, table_fqn):
        table = self.tables.get(table_fqn)
        return deepcopy(table) if table else None


class FakeEnrichmentRunner:
    calls = []

    def __init__(self, om, settings):
        self._om = om
        self._settings = settings

    def run(self, table_fqns):
        self.calls.append(list(table_fqns))
        if len(self.calls) == 2:
            table = self._om.tables["Redshift.dev.silver.sil_orders"]
            table["columns"][0]["description"] = "Order identifier."
        return {
            "dry_run": self._settings.dry_run,
            "tables_seen": len(table_fqns),
            "tables_changed": 0,
            "tables_patched": 0,
            "patch_errors": 0,
            "errors": [],
        }

    def close(self):
        pass


class ErroringEnrichmentRunner:
    calls = []

    def __init__(self, om, settings):
        self._settings = settings

    def run(self, table_fqns):
        self.calls.append(list(table_fqns))
        return {
            "dry_run": self._settings.dry_run,
            "tables_seen": len(table_fqns),
            "tables_changed": 0,
            "tables_patched": 0,
            "patch_errors": len(table_fqns),
            "errors": [{"table_fqn": table_fqn, "error": "simulated failure"} for table_fqn in table_fqns],
        }

    def close(self):
        pass


def test_scan_detects_missing_descriptions_data_products_and_duplicate_columns(tmp_path):
    om = FakeOpenMetadata(
        [
            {
                "id": "table-1",
                "fullyQualifiedName": "Redshift.dev.silver.sil_delivery",
                "description": "",
                "dataProducts": [{"fullyQualifiedName": "FulfillmentPerformance"}],
                "columns": [
                    {"name": "offer_model", "description": ""},
                    {"name": "Offer Model", "description": "Offer model."},
                ],
            }
        ]
    )
    runner = SilverSchemaBatchRunner(SilverSchemaBatchSettings(log_prefix=str(tmp_path / "silver")), om=om)

    scans = runner.scan_tables(["Redshift.dev.silver.sil_delivery"])

    assert scans[0].table_description_missing is True
    assert scans[0].missing_column_names == ["offer_model"]
    assert scans[0].data_products == ["FulfillmentPerformance"]
    assert scans[0].duplicate_column_groups == {"offermodel": ["offer_model", "Offer Model"]}


def test_remove_data_products_uses_asset_remove_payload(tmp_path):
    om = FakeOpenMetadata(
        [
            {
                "id": "table-1",
                "fullyQualifiedName": "Redshift.dev.silver.sil_delivery",
                "description": "Delivery table.",
                "dataProducts": [{"fullyQualifiedName": "FulfillmentPerformance"}],
                "columns": [{"name": "order_id", "description": "Order identifier."}],
            }
        ]
    )
    settings = SilverSchemaBatchSettings(log_prefix=str(tmp_path / "silver"), apply=True)
    runner = SilverSchemaBatchRunner(settings, om=om)

    scans = runner.scan_tables(["Redshift.dev.silver.sil_delivery"])
    results = runner.remove_data_products(scans)

    assert results[0].status == "verified_empty"
    assert om.client.put_calls == [
        (
            "/api/v1/dataProducts/FulfillmentPerformance/assets/remove",
            {"assets": [{"id": "table-1", "type": "table"}]},
        )
    ]


def test_batch_retries_only_residual_tables(tmp_path):
    FakeEnrichmentRunner.calls = []
    om = FakeOpenMetadata(
        [
            {
                "id": "table-1",
                "fullyQualifiedName": "Redshift.dev.silver.sil_orders",
                "description": "Orders table.",
                "dataProducts": [],
                "columns": [{"name": "order_id", "description": ""}],
            },
            {
                "id": "table-2",
                "fullyQualifiedName": "Redshift.dev.silver.sil_products",
                "description": "Products table.",
                "dataProducts": [],
                "columns": [{"name": "product_id", "description": "Product identifier."}],
            },
        ]
    )
    settings = SilverSchemaBatchSettings(
        table_patterns=["Redshift.dev.silver.*"],
        log_prefix=str(tmp_path / "silver"),
        apply=True,
        max_retries=1,
    )

    def factory(llm_settings):
        return FakeEnrichmentRunner(om, llm_settings)

    runner = SilverSchemaBatchRunner(settings, om=om, enrichment_runner_factory=factory)
    summary = runner.run()

    assert FakeEnrichmentRunner.calls == [
        ["Redshift.dev.silver.sil_orders", "Redshift.dev.silver.sil_products"],
        ["Redshift.dev.silver.sil_orders"],
    ]
    assert summary["success"] is True
    assert summary["final"]["missing_column_descriptions"] == 0


def test_batch_resume_uses_residual_targets(tmp_path):
    FakeEnrichmentRunner.calls = []
    om = FakeOpenMetadata(
        [
            {
                "id": "table-1",
                "fullyQualifiedName": "Redshift.dev.silver.sil_orders",
                "description": "Orders table.",
                "dataProducts": [],
                "columns": [{"name": "order_id", "description": ""}],
            },
            {
                "id": "table-2",
                "fullyQualifiedName": "Redshift.dev.silver.sil_products",
                "description": "Products table.",
                "dataProducts": [],
                "columns": [{"name": "product_id", "description": "Product identifier."}],
            },
        ]
    )
    log_prefix = str(tmp_path / "silver")

    def factory(llm_settings):
        return FakeEnrichmentRunner(om, llm_settings)

    first = SilverSchemaBatchRunner(
        SilverSchemaBatchSettings(
            table_patterns=["Redshift.dev.silver.*"],
            log_prefix=log_prefix,
            apply=True,
            max_retries=0,
        ),
        om=om,
        enrichment_runner_factory=factory,
    ).run()
    assert first["success"] is False

    second = SilverSchemaBatchRunner(
        SilverSchemaBatchSettings(
            table_patterns=["Redshift.dev.silver.*"],
            log_prefix=log_prefix,
            apply=True,
            max_retries=1,
            resume=True,
        ),
        om=om,
        enrichment_runner_factory=factory,
    ).run()

    assert FakeEnrichmentRunner.calls == [
        ["Redshift.dev.silver.sil_orders", "Redshift.dev.silver.sil_products"],
        ["Redshift.dev.silver.sil_orders"],
    ]
    assert second["success"] is True


def test_batch_resume_noops_after_successful_completion(tmp_path):
    FakeEnrichmentRunner.calls = []
    om = FakeOpenMetadata(
        [
            {
                "id": "table-1",
                "fullyQualifiedName": "Redshift.dev.silver.sil_products",
                "description": "Products table.",
                "dataProducts": [],
                "columns": [{"name": "product_id", "description": "Product identifier."}],
            }
        ]
    )
    log_prefix = str(tmp_path / "silver")

    def factory(llm_settings):
        return FakeEnrichmentRunner(om, llm_settings)

    first = SilverSchemaBatchRunner(
        SilverSchemaBatchSettings(
            table_patterns=["Redshift.dev.silver.*"],
            log_prefix=log_prefix,
            apply=True,
            max_retries=0,
        ),
        om=om,
        enrichment_runner_factory=factory,
    ).run()
    second = SilverSchemaBatchRunner(
        SilverSchemaBatchSettings(
            table_patterns=["Redshift.dev.silver.*"],
            log_prefix=log_prefix,
            apply=True,
            resume=True,
        ),
        om=om,
        enrichment_runner_factory=factory,
    ).run()

    assert first["success"] is True
    assert second["resume_noop"] is True
    assert FakeEnrichmentRunner.calls == [["Redshift.dev.silver.sil_products"]]


def test_batch_quarantines_repeated_table_errors(tmp_path):
    ErroringEnrichmentRunner.calls = []
    om = FakeOpenMetadata(
        [
            {
                "id": "table-1",
                "fullyQualifiedName": "Redshift.dev.silver.sil_orders",
                "description": "Orders table.",
                "dataProducts": [],
                "columns": [{"name": "order_id", "description": ""}],
            }
        ]
    )
    settings = SilverSchemaBatchSettings(
        table_patterns=["Redshift.dev.silver.*"],
        log_prefix=str(tmp_path / "silver"),
        apply=True,
        max_retries=2,
        quarantine_after_attempts=2,
    )

    def factory(llm_settings):
        return ErroringEnrichmentRunner(om, llm_settings)

    summary = SilverSchemaBatchRunner(settings, om=om, enrichment_runner_factory=factory).run()

    assert ErroringEnrichmentRunner.calls == [
        ["Redshift.dev.silver.sil_orders"],
        ["Redshift.dev.silver.sil_orders"],
    ]
    assert summary["success"] is False
    assert summary["quarantined_tables"][0]["table_fqn"] == "Redshift.dev.silver.sil_orders"
    assert "quarantined" in " ".join(summary["diagnosis"]["findings"])
