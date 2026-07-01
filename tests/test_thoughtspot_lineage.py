from thoughtspot_lineage.models import ThoughtSpotObject, TMLDocument
from thoughtspot_lineage.runner import ThoughtSpotLineageRunner
from thoughtspot_lineage.settings import ThoughtSpotLineageSettings
from thoughtspot_lineage.thoughtspot import ThoughtSpotClient, _extract_token
from thoughtspot_lineage.tml import (
    candidate_table_fqns,
    extract_columns,
    extract_data_model_lineage,
    extract_liveboard_data_model_ids,
    extract_model_table_refs,
    extract_source_tables,
    parse_tml_document,
    source_ref_from_fqn,
)


LIVEBOARD_ID = "123e4567-e89b-12d3-a456-426614174000"
WORKSHEET_ID = "123e4567-e89b-12d3-a456-426614174001"
MODEL_ID = "123e4567-e89b-12d3-a456-426614174002"


def test_liveboard_tml_extracts_data_model_ids_from_answer_tables():
    document = {
        "liveboard": {
            "visualizations": [
                {
                    "answer": {
                        "tables": [
                            {"fqn": f"Product Worksheet [{WORKSHEET_ID}]"},
                        ]
                    }
                }
            ]
        }
    }

    assert extract_liveboard_data_model_ids(document) == [WORKSHEET_ID]


def test_data_model_tml_extracts_source_tables_and_columns():
    document = parse_tml_document(
        {
            "worksheet": {
                "tables": [
                    {
                        "fqn": "Redshift-Dev-Connection.dev.silver.sil_product_dim",
                        "columns": [
                            {"name": "product_id", "data_type": "INT64", "description": "Product identifier"},
                        ],
                    }
                ]
            }
        }
    )

    refs = extract_source_tables(document)
    columns = extract_columns(document)

    assert refs[0].connection == "Redshift-Dev-Connection"
    assert refs[0].database == "dev"
    assert refs[0].schema == "silver"
    assert refs[0].table == "sil_product_dim"
    assert columns == [{"name": "product_id", "dataType": "BIGINT", "description": "Product identifier"}]


def test_candidate_table_fqns_uses_om_database_service_prefix():
    ref = source_ref_from_fqn("Redshift-Dev-Connection.dev.gold.gold_customer_dim")

    assert ref is not None
    assert candidate_table_fqns(ref, ["Redshift"]) == ["Redshift.dev.gold.gold_customer_dim"]


def test_candidate_table_fqns_includes_schema_aliases():
    ref = source_ref_from_fqn("Thoughtspot-Readonly.dev.analytics_gold.gold_handbag_report")

    assert ref is not None
    assert candidate_table_fqns(ref, ["Redshift"], {"analytics_gold": "gold"}) == [
        "Redshift.dev.analytics_gold.gold_handbag_report",
        "Redshift.dev.gold.gold_handbag_report",
    ]


def test_extract_model_table_refs_from_model_tml():
    document = {
        "model": {
            "model_tables": [
                {"name": "gold_handbag_report", "fqn": "59b6d7a4-a8ef-4718-973a-0a7a9b1c5a23"},
                {"name": "br_dates", "fqn": "b9df3ced-9d57-46ad-982c-875bb4865d48"},
            ]
        }
    }

    assert extract_model_table_refs(document) == [
        "59b6d7a4-a8ef-4718-973a-0a7a9b1c5a23",
        "b9df3ced-9d57-46ad-982c-875bb4865d48",
    ]


def test_extract_source_tables_from_sql_view_query():
    document = {
        "sql_view": {
            "name": "Early Refunds View",
            "sql_query": """
                with early_refunds as (
                    select * from bronze.br_fdm4u_change_tracking
                )
                select *
                from early_refunds ef
                join silver.sil_customer_dim cd on cd.customer_id = ef.customer_id
                left join dev.gold.gold_order_fact gof on gof.order_id = ef.order_id
                join downstream d on d.order_id = ef.order_id
                join analytics_public.heap_country_code_relation hccr on hccr.country_code = cd.country_code
            """,
        }
    }

    refs = extract_source_tables(document)

    assert [(ref.database, ref.schema, ref.table) for ref in refs] == [
        (None, "bronze", "br_fdm4u_change_tracking"),
        (None, "silver", "sil_customer_dim"),
        ("dev", "gold", "gold_order_fact"),
        (None, "analytics_public", "heap_country_code_relation"),
    ]
    assert candidate_table_fqns(refs[0], ["Redshift.dev", "Redshift"])[:2] == [
        "Redshift.dev.bronze.br_fdm4u_change_tracking",
        "Redshift.bronze.br_fdm4u_change_tracking",
    ]
    assert candidate_table_fqns(refs[-1], ["Redshift.dev"], {"analytics_public": "public"}) == [
        "Redshift.dev.analytics_public.heap_country_code_relation",
        "Redshift.dev.public.heap_country_code_relation",
    ]


def test_extract_data_model_lineage_defaults_unknown_column_when_missing_columns():
    tml = TMLDocument(
        identifier=WORKSHEET_ID,
        name="Product Worksheet",
        object_type="LOGICAL_TABLE",
        document={"worksheet": {"tables": [{"db": "dev", "schema": "silver", "db_table": "sil_product_dim"}]}},
    )

    lineage = extract_data_model_lineage(tml, fallback_host="https://thoughtspot.example.com")

    assert lineage.columns == [{"name": "unknown", "dataType": "UNKNOWN"}]
    assert lineage.source_tables[0].table == "sil_product_dim"
    assert lineage.source_url == f"https://thoughtspot.example.com/#/data/tables/{WORKSHEET_ID}"


def test_settings_uses_ts_user_and_password_env_names_by_default(monkeypatch):
    monkeypatch.setenv("TS_HOST", "https://thoughtspot.example.com")
    monkeypatch.setenv("TS_USER", "svc-user")
    monkeypatch.setenv("TS_PASSWORD", "secret")
    monkeypatch.delenv("TS_API_TOKEN", raising=False)

    settings = ThoughtSpotLineageSettings.load(config_path="/tmp/missing-thoughtspot-lineage-config.json")

    assert settings.username_password() == ("svc-user", "secret")
    assert settings.api_token() is None
    settings.validate()


def test_settings_can_use_ts_secret_key_without_password(monkeypatch):
    monkeypatch.setenv("TS_HOST", "https://thoughtspot.example.com")
    monkeypatch.setenv("TS_USER", "svc-user")
    monkeypatch.setenv("TS_SECRET_KEY", "trusted-secret")
    monkeypatch.delenv("TS_PASSWORD", raising=False)
    monkeypatch.delenv("TS_API_TOKEN", raising=False)

    settings = ThoughtSpotLineageSettings.load(config_path="/tmp/missing-thoughtspot-lineage-config.json")

    assert settings.username_secret_key() == ("svc-user", "trusted-secret")
    settings.validate()


def test_settings_strips_query_from_ts_host_and_derives_org_id(monkeypatch):
    monkeypatch.setenv("TS_HOST", "https://aloyoga.thoughtspot.cloud/?orgId=42")
    monkeypatch.setenv("TS_USER", "svc-user")
    monkeypatch.setenv("TS_PASSWORD", "secret")
    monkeypatch.setenv("TS_ORG_ID", "")
    monkeypatch.setenv("TS_ORG_IDENTIFIER", "")
    monkeypatch.delenv("TS_API_TOKEN", raising=False)

    settings = ThoughtSpotLineageSettings.load(config_path="/tmp/missing-thoughtspot-lineage-config.json")

    assert settings.ts_host == "https://aloyoga.thoughtspot.cloud"
    assert settings.ts_org_id == 42


def test_extract_token_handles_nested_auth_response():
    assert _extract_token([{"data": {"token": "abc123"}}]) == "abc123"
    assert _extract_token([{"access_token": "Bearer xyz789"}]) == "Bearer xyz789"


def test_client_prefers_secret_key_over_password(monkeypatch):
    calls = []

    class RecordingClient:
        def __init__(self, *args, **kwargs):
            self.headers = {}

        def post(self, url, json):
            calls.append(json)

            class Response:
                status_code = 200
                text = '{"token": "minted"}'

                def json(self):
                    return {"token": "minted"}

            return Response()

    monkeypatch.setenv("TS_HOST", "https://thoughtspot.example.com")
    monkeypatch.setenv("TS_USER", "svc-user")
    monkeypatch.setenv("TS_PASSWORD", "password")
    monkeypatch.setenv("TS_SECRET_KEY", "secret-key")
    monkeypatch.delenv("TS_API_TOKEN", raising=False)
    monkeypatch.setattr("thoughtspot_lineage.thoughtspot.httpx.Client", RecordingClient)

    settings = ThoughtSpotLineageSettings.load(config_path="/tmp/missing-thoughtspot-lineage-config.json")
    client = ThoughtSpotClient.from_settings(settings)

    assert calls[0]["secret_key"] == "secret-key"
    assert "password" not in calls[0]
    assert client._client.headers["Authorization"] == "Bearer minted"


class FakeThoughtSpot:
    host = "https://thoughtspot.example.com"

    def __init__(self):
        self.liveboard = ThoughtSpotObject(
            identifier=LIVEBOARD_ID,
            name="Product Liveboard",
            object_type="LIVEBOARD",
            source_url=f"{self.host}/#/pinboard/{LIVEBOARD_ID}",
        )

    def close(self):
        pass

    def search_metadata(self, object_type, identifiers=None, include_details=False, limit=None, tag_identifiers=None):
        return [self.liveboard]

    def export_tml(self, object_ids, export_associated=False):
        docs = []
        for object_id in object_ids:
            if object_id == LIVEBOARD_ID:
                docs.append(
                    TMLDocument(
                        identifier=LIVEBOARD_ID,
                        name="Product Liveboard",
                        object_type="LIVEBOARD",
                        document={
                            "liveboard": {
                                "visualizations": [{"answer": {"tables": [{"fqn": f"Worksheet [{WORKSHEET_ID}]"}]}}]
                            }
                        },
                    )
                )
            elif object_id == WORKSHEET_ID:
                docs.append(
                    TMLDocument(
                        identifier=WORKSHEET_ID,
                        name="Product Worksheet",
                        object_type="LOGICAL_TABLE",
                        document={
                            "worksheet": {
                                "tables": [
                                    {
                                        "fqn": "Redshift-Dev-Connection.dev.silver.sil_product_dim",
                                        "columns": [{"name": "product_id", "data_type": "INT64"}],
                                    }
                                ]
                            }
                        },
                    )
                )
        return docs

    def export_tml_metadata(self, metadata, export_associated=False):
        return self.export_tml([item["identifier"] for item in metadata], export_associated=export_associated)


class FakeOpenMetadata:
    def __init__(self):
        self.lineage = []
        self.dashboard_services = {}
        self.dashboards = {}
        self.data_models = {}
        self.tables = {
            "Redshift.dev.silver.sil_product_dim": {
                "id": "table-1",
                "fullyQualifiedName": "Redshift.dev.silver.sil_product_dim",
            }
        }

    def close(self):
        pass

    def get_table(self, table_fqn):
        return self.tables.get(table_fqn)

    def get_dashboard_service(self, service_name):
        return self.dashboard_services.get(service_name)

    def ensure_dashboard_service(self, service_name, display_name, description, dry_run, refresh_existing):
        if dry_run:
            return None, True
        entity = {"id": "service-1", "fullyQualifiedName": service_name}
        self.dashboard_services[service_name] = entity
        return entity, True

    def get_dashboard(self, dashboard_fqn):
        return self.dashboards.get(dashboard_fqn)

    def ensure_dashboard(
        self,
        service_name,
        dashboard_name,
        display_name,
        description,
        source_url,
        data_model_fqns,
        dry_run,
        refresh_existing,
    ):
        fqn = f"{service_name}.{dashboard_name}"
        if dry_run:
            return None, True
        entity = {"id": "dashboard-1", "fullyQualifiedName": fqn}
        self.dashboards[fqn] = entity
        return entity, True

    def get_dashboard_data_model(self, data_model_fqn):
        return self.data_models.get(data_model_fqn)

    def ensure_dashboard_data_model(
        self,
        service_name,
        data_model_name,
        display_name,
        description,
        source_url,
        columns,
        dry_run,
        refresh_existing,
    ):
        fqn = f"{service_name}.{data_model_name}"
        if dry_run:
            return None, True
        entity = {"id": "data-model-1", "fullyQualifiedName": fqn}
        self.data_models[fqn] = entity
        return entity, True

    def add_lineage(self, from_entity_id, from_entity_type, to_entity_id, to_entity_type, description):
        self.lineage.append((from_entity_type, from_entity_id, to_entity_type, to_entity_id))


class FakeThoughtSpotModelFirst:
    host = "https://thoughtspot.example.com"

    def __init__(self):
        self.searches = []

    def close(self):
        pass

    def resolve_tag_identifiers(self, tag_names):
        return ["tag-certify-model" if tag_name == "Certify Model" else tag_name for tag_name in tag_names]

    def search_metadata(self, object_type, identifiers=None, include_details=False, limit=None, tag_identifiers=None):
        self.searches.append(
            {
                "object_type": object_type,
                "identifiers": identifiers,
                "tag_identifiers": tag_identifiers,
                "include_details": include_details,
            }
        )
        if object_type == "LOGICAL_TABLE":
            if tag_identifiers and "tag-certify-model" not in tag_identifiers:
                return []
            return [
                ThoughtSpotObject(
                    identifier=MODEL_ID,
                    name="Certified Product Model",
                    object_type="LOGICAL_TABLE",
                    raw={},
                )
            ]
        return [
            ThoughtSpotObject(
                identifier=LIVEBOARD_ID,
                name="Product Liveboard",
                object_type="LIVEBOARD",
                source_url=f"{self.host}/#/pinboard/{LIVEBOARD_ID}",
            )
        ]

    def export_tml_metadata(self, metadata, export_associated=False):
        docs = []
        for item in metadata:
            identifier = item["identifier"]
            if identifier == MODEL_ID:
                docs.append(
                    TMLDocument(
                        identifier=MODEL_ID,
                        name="Certified Product Model",
                        object_type="model",
                        document={
                            "model": {
                                "name": "Certified Product Model",
                                "model_tables": [
                                    {
                                        "name": "sil_product_dim",
                                        "fqn": "Redshift-Dev-Connection.dev.silver.sil_product_dim",
                                    }
                                ],
                                "columns": [{"name": "product_id", "column_id": "sil_product_dim::product_id"}],
                            }
                        },
                    )
                )
            elif identifier == LIVEBOARD_ID:
                docs.append(
                    TMLDocument(
                        identifier=LIVEBOARD_ID,
                        name="Product Liveboard",
                        object_type="LIVEBOARD",
                        document={"liveboard": {"visualizations": [{"answer": {"tables": [{"fqn": MODEL_ID}]}}]}},
                    )
                )
        return docs


def test_runner_dry_run_plans_lineage_without_writes(tmp_path):
    settings = ThoughtSpotLineageSettings(
        dry_run=True,
        db_service_prefixes=["Redshift"],
        audit_file=str(tmp_path / "audit.jsonl"),
        progress_log_file=str(tmp_path / "liveboards.log"),
        plan_file=str(tmp_path / "plan.json"),
    )
    fake_om = FakeOpenMetadata()

    summary = ThoughtSpotLineageRunner(settings, ts=FakeThoughtSpot(), om=fake_om).run(liveboard_ids=[LIVEBOARD_ID])

    assert summary.liveboards_seen == 1
    assert summary.lineage_operations_planned == 2
    assert summary.lineage_operations_applied == 0
    assert fake_om.lineage == []
    assert (tmp_path / "plan.json").exists()


def test_runner_audit_skips_completed_liveboard(tmp_path):
    settings = ThoughtSpotLineageSettings(
        dry_run=False,
        db_service_prefixes=["Redshift"],
        audit_file=str(tmp_path / "audit.jsonl"),
        progress_log_file=str(tmp_path / "liveboards.log"),
        plan_file=str(tmp_path / "plan.json"),
    )
    fake_om = FakeOpenMetadata()
    runner = ThoughtSpotLineageRunner(settings, ts=FakeThoughtSpot(), om=fake_om)

    first = runner.run(liveboard_ids=[LIVEBOARD_ID])
    second = runner.run(liveboard_ids=[LIVEBOARD_ID])

    assert first.lineage_operations_applied == 2
    assert second.liveboards_skipped_audit == 1
    assert len(fake_om.lineage) == 2


def test_runner_model_first_plans_table_model_liveboard_lineage(tmp_path):
    settings = ThoughtSpotLineageSettings(
        dry_run=True,
        db_service_prefixes=["Redshift"],
        audit_file=str(tmp_path / "audit.jsonl"),
        progress_log_file=str(tmp_path / "liveboards.log"),
        plan_file=str(tmp_path / "plan.json"),
    )

    fake_ts = FakeThoughtSpotModelFirst()

    summary = ThoughtSpotLineageRunner(
        settings,
        ts=fake_ts,
        om=FakeOpenMetadata(),
    ).run_models(model_ids=[MODEL_ID])

    assert summary.data_models_parsed == 1
    assert summary.liveboards_processed == 1
    assert summary.om_tables_matched == 1
    assert summary.lineage_operations_planned == 2
    assert summary.models[0]["associated_liveboards"][0]["liveboard_id"] == LIVEBOARD_ID


def test_runner_model_first_discovers_models_by_certify_model_tag(tmp_path):
    settings = ThoughtSpotLineageSettings(
        dry_run=True,
        db_service_prefixes=["Redshift"],
        audit_file=str(tmp_path / "audit.jsonl"),
        progress_log_file=str(tmp_path / "liveboards.log"),
        plan_file=str(tmp_path / "plan.json"),
    )
    fake_ts = FakeThoughtSpotModelFirst()

    summary = ThoughtSpotLineageRunner(
        settings,
        ts=fake_ts,
        om=FakeOpenMetadata(),
    ).run_models(model_tag="Certify Model")

    assert summary.data_models_parsed == 1
    assert summary.liveboards_processed == 1
    assert summary.om_tables_matched == 1
    assert summary.lineage_operations_planned == 2
    assert summary.models[0]["model_tags"] == ["Certify Model"]
    assert any(
        search["object_type"] == "LOGICAL_TABLE"
        and search["tag_identifiers"] == ["tag-certify-model"]
        for search in fake_ts.searches
    )
