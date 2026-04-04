"""
Tests for src/discovery.py – asset discovery and data models.
"""
import pytest
from unittest.mock import MagicMock, call
from urllib.parse import quote

from unittest.mock import MagicMock

from src.discovery import (
    AssetType,
    EntityReference,
    TagLabel,
    DiscoveredAsset,
    AssetDiscovery,
)
from src.http_client import NotFoundError, ProxyAwareClient
from tests.conftest import make_api_table_response, make_api_response


@pytest.fixture
def api_client():
    """Full MagicMock standing in for ProxyAwareClient (no real HTTP)."""
    return MagicMock(spec=ProxyAwareClient)


# ---------------------------------------------------------------------------
# AssetType
# ---------------------------------------------------------------------------

class TestAssetType:
    @pytest.mark.parametrize("value,expected", [
        ("tables", AssetType.TABLES),
        ("table", AssetType.TABLES),
        ("dashboards", AssetType.DASHBOARDS),
        ("dashboard", AssetType.DASHBOARDS),
        ("pipelines", AssetType.PIPELINES),
        ("pipeline", AssetType.PIPELINES),
        ("topics", AssetType.TOPICS),
        ("topic", AssetType.TOPICS),
        ("mlmodels", AssetType.ML_MODELS),
        ("ml_models", AssetType.ML_MODELS),
        ("containers", AssetType.CONTAINERS),
        ("container", AssetType.CONTAINERS),
    ])
    def test_from_string_valid(self, value, expected):
        assert AssetType.from_string(value) == expected

    def test_from_string_case_insensitive(self):
        assert AssetType.from_string("TABLES") == AssetType.TABLES

    def test_from_string_unknown_raises(self):
        with pytest.raises(ValueError, match="Unknown asset type"):
            AssetType.from_string("unknown_type")


# ---------------------------------------------------------------------------
# EntityReference
# ---------------------------------------------------------------------------

class TestEntityReference:
    def test_from_dict_basic(self):
        data = {"id": "u1", "type": "user", "name": "alice", "fullyQualifiedName": "alice"}
        ref = EntityReference.from_dict(data)
        assert ref.id == "u1"
        assert ref.type == "user"
        assert ref.name == "alice"
        assert ref.fullyQualifiedName == "alice"

    def test_from_dict_missing_fields_default_empty(self):
        ref = EntityReference.from_dict({})
        assert ref.id == ""
        assert ref.type == ""
        assert ref.name == ""
        assert ref.fullyQualifiedName is None

    def test_to_dict_excludes_fqn_when_none(self):
        ref = EntityReference(id="u1", type="user", name="alice")
        d = ref.to_dict()
        assert "fullyQualifiedName" not in d

    def test_to_dict_includes_fqn_when_set(self):
        ref = EntityReference(id="u1", type="user", name="alice", fullyQualifiedName="alice")
        d = ref.to_dict()
        assert d["fullyQualifiedName"] == "alice"


# ---------------------------------------------------------------------------
# TagLabel
# ---------------------------------------------------------------------------

class TestTagLabel:
    def test_from_dict(self):
        data = {"tagFQN": "PII.Sensitive", "labelType": "Manual", "state": "Confirmed", "source": "Classification"}
        tag = TagLabel.from_dict(data)
        assert tag.tagFQN == "PII.Sensitive"
        assert tag.labelType == "Manual"
        assert tag.state == "Confirmed"

    def test_defaults(self):
        tag = TagLabel(tagFQN="Tier.Tier1")
        assert tag.labelType == "Manual"
        assert tag.state == "Confirmed"
        assert tag.source == "Classification"

    def test_to_dict_round_trip(self):
        tag = TagLabel(tagFQN="PII.Sensitive")
        d = tag.to_dict()
        tag2 = TagLabel.from_dict(d)
        assert tag2.tagFQN == tag.tagFQN


# ---------------------------------------------------------------------------
# DiscoveredAsset
# ---------------------------------------------------------------------------

class TestDiscoveredAsset:
    def test_from_api_response_basic_fields(self, sample_table_data):
        asset = DiscoveredAsset.from_api_response(sample_table_data, AssetType.TABLES)
        assert asset.id == "aaaaaaaa-0000-0000-0000-000000000001"
        assert asset.name == "orders"
        assert asset.fullyQualifiedName == "mysql_prod.ecommerce.public.orders"
        assert asset.asset_type == AssetType.TABLES

    def test_from_api_response_parses_service_name(self, sample_table_data):
        asset = DiscoveredAsset.from_api_response(sample_table_data, AssetType.TABLES)
        assert asset.service == "mysql_prod"

    def test_from_api_response_parses_database_schema(self, sample_table_data):
        asset = DiscoveredAsset.from_api_response(sample_table_data, AssetType.TABLES)
        assert asset.database == "ecommerce"
        assert asset.schema_name == "public"

    def test_from_api_response_no_description(self, sample_table_data):
        asset = DiscoveredAsset.from_api_response(sample_table_data, AssetType.TABLES)
        assert asset.has_description() is False

    def test_from_api_response_with_description(self):
        data = make_api_table_response(description="Order transactions")
        asset = DiscoveredAsset.from_api_response(data, AssetType.TABLES)
        assert asset.has_description() is True

    def test_from_api_response_parses_tags(self):
        data = make_api_table_response(tags=[
            {"tagFQN": "PII.Sensitive", "labelType": "Manual", "state": "Confirmed", "source": "Classification"}
        ])
        asset = DiscoveredAsset.from_api_response(data, AssetType.TABLES)
        assert asset.has_tags() is True
        assert asset.has_tag("PII.Sensitive")

    def test_from_api_response_parses_owner(self):
        data = make_api_table_response(owner={"id": "t1", "type": "team", "name": "DataEng"})
        asset = DiscoveredAsset.from_api_response(data, AssetType.TABLES)
        assert asset.has_owner() is True
        assert asset.owner.name == "DataEng"

    def test_has_tag_case_insensitive(self):
        data = make_api_table_response(tags=[
            {"tagFQN": "PII.Sensitive", "labelType": "Manual", "state": "Confirmed", "source": "Classification"}
        ])
        asset = DiscoveredAsset.from_api_response(data, AssetType.TABLES)
        assert asset.has_tag("pii.sensitive") is True

    def test_get_api_path_url_encodes_fqn(self, sample_asset):
        path = sample_asset.get_api_path()
        encoded = quote("mysql_prod.ecommerce.public.orders", safe='')
        assert path == f"/api/v1/tables/name/{encoded}"

    def test_has_description_blank_string_is_false(self):
        data = make_api_table_response(description="   ")
        asset = DiscoveredAsset.from_api_response(data, AssetType.TABLES)
        assert asset.has_description() is False


# ---------------------------------------------------------------------------
# AssetDiscovery
# ---------------------------------------------------------------------------

class TestAssetDiscoveryDiscoverAssets:
    def test_yields_assets_single_page(self, api_client, agent_config, mock_logger):
        page = {
            "data": [make_api_table_response()],
            "paging": {"total": 1, "after": None},
        }
        api_client.get.return_value = make_api_response(page)
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        assets = list(discovery.discover_assets(AssetType.TABLES))
        assert len(assets) == 1
        assert assets[0].name == "orders"

    def test_paginates_across_multiple_pages(self, api_client, agent_config, mock_logger):
        page1 = {
            "data": [make_api_table_response(name="t1", fullyQualifiedName="svc.db.s.t1",
                                              id="aaaaaaaa-0000-0000-0000-000000000001")],
            "paging": {"total": 2, "after": "cursor-abc"},
        }
        page2 = {
            "data": [make_api_table_response(name="t2", fullyQualifiedName="svc.db.s.t2",
                                              id="aaaaaaaa-0000-0000-0000-000000000002")],
            "paging": {"total": 2, "after": None},
        }
        api_client.get.side_effect = [make_api_response(page1), make_api_response(page2)]
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        assets = list(discovery.discover_assets(AssetType.TABLES))
        assert len(assets) == 2
        assert api_client.get.call_count == 2

    def test_stops_at_max_records(self, api_client, agent_config, mock_logger):
        agent_config.pagination.max_records = 1
        page = {
            "data": [
                make_api_table_response(name="t1", id="id1", fullyQualifiedName="s.d.sc.t1"),
                make_api_table_response(name="t2", id="id2", fullyQualifiedName="s.d.sc.t2"),
            ],
            "paging": {"total": 5, "after": "cursor"},
        }
        api_client.get.return_value = make_api_response(page)
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        assets = list(discovery.discover_assets(AssetType.TABLES))
        assert len(assets) == 1

    def test_empty_response_stops_iteration(self, api_client, agent_config, mock_logger):
        api_client.get.return_value = make_api_response(None)
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        assets = list(discovery.discover_assets(AssetType.TABLES))
        assert assets == []


class TestAssetDiscoveryGetByFqn:
    def test_returns_asset_when_found(self, api_client, agent_config, mock_logger):
        api_client.get.return_value = make_api_response(make_api_table_response())
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        asset = discovery.get_asset_by_fqn(AssetType.TABLES, "mysql_prod.ecommerce.public.orders")
        assert asset is not None
        assert asset.name == "orders"

    def test_returns_none_on_not_found(self, api_client, agent_config, mock_logger):
        api_client.get.side_effect = NotFoundError("not found", status_code=404)
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        asset = discovery.get_asset_by_fqn(AssetType.TABLES, "nonexistent.fqn")
        assert asset is None

    def test_url_encodes_fqn_in_path(self, api_client, agent_config, mock_logger):
        api_client.get.return_value = make_api_response(make_api_table_response())
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        fqn = "mysql_prod.ecommerce.public.orders"
        discovery.get_asset_by_fqn(AssetType.TABLES, fqn)
        path = api_client.get.call_args[0][0]
        assert quote(fqn, safe='') in path


class TestAssetDiscoveryCountAssets:
    def test_returns_total_from_paging(self, api_client, agent_config, mock_logger):
        api_client.get.return_value = make_api_response({"data": [], "paging": {"total": 42}})
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        assert discovery.count_assets(AssetType.TABLES) == 42

    def test_returns_zero_on_empty_response(self, api_client, agent_config, mock_logger):
        api_client.get.return_value = make_api_response(None)
        discovery = AssetDiscovery(api_client, agent_config, mock_logger)
        assert discovery.count_assets(AssetType.TABLES) == 0
