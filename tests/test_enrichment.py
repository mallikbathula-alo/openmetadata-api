"""
Tests for src/enrichment.py – metadata enrichment data models and dry-run logic.
"""
import pytest
from unittest.mock import MagicMock, patch

from src.enrichment import (
    PatchOperation,
    PatchOp,
    EnrichmentResult,
    MetadataEnricher,
)
from src.http_client import ProxyAwareClient
from src.discovery import AssetType, DiscoveredAsset
from tests.conftest import make_api_table_response, make_api_response


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_mock_client():
    """Return a MagicMock that behaves like ProxyAwareClient."""
    client = MagicMock(spec=ProxyAwareClient)
    return client


def make_enricher(agent_config, mock_logger, client=None, dry_run=False):
    agent_config.enrichment.dry_run = dry_run
    c = client or make_mock_client()
    with patch("src.enrichment.AssetProvisioner"):
        enricher = MetadataEnricher(c, agent_config, mock_logger)
    return enricher, c


# ---------------------------------------------------------------------------
# PatchOp
# ---------------------------------------------------------------------------

class TestPatchOp:
    def test_to_dict_add(self):
        op = PatchOp(op=PatchOperation.ADD, path="/description", value="My table")
        d = op.to_dict()
        assert d == {"op": "add", "path": "/description", "value": "My table"}

    def test_to_dict_remove_no_value(self):
        op = PatchOp(op=PatchOperation.REMOVE, path="/description")
        d = op.to_dict()
        assert d == {"op": "remove", "path": "/description"}
        assert "value" not in d

    def test_to_dict_replace(self):
        op = PatchOp(op=PatchOperation.REPLACE, path="/description", value="Updated")
        d = op.to_dict()
        assert d["op"] == "replace"
        assert d["value"] == "Updated"

    def test_to_dict_move_includes_from(self):
        op = PatchOp(op=PatchOperation.MOVE, path="/newField", from_path="/oldField")
        d = op.to_dict()
        assert d["from"] == "/oldField"
        assert d["path"] == "/newField"

    def test_none_value_not_included(self):
        op = PatchOp(op=PatchOperation.ADD, path="/tags/0", value=None)
        d = op.to_dict()
        assert "value" not in d

    def test_all_operations_serialise(self):
        for op_type in PatchOperation:
            op = PatchOp(op=op_type, path="/field", value="x")
            d = op.to_dict()
            assert d["op"] == op_type.value


# ---------------------------------------------------------------------------
# EnrichmentResult
# ---------------------------------------------------------------------------

class TestEnrichmentResult:
    def test_success_result(self, sample_asset):
        result = EnrichmentResult(
            asset_fqn=sample_asset.fullyQualifiedName,
            asset_type=sample_asset.asset_type,
            operation="add_description",
            success=True,
            field_changed="description",
            new_value="My table",
        )
        assert result.success is True
        assert result.error is None
        assert result.skipped is False

    def test_failed_result(self, sample_asset):
        result = EnrichmentResult(
            asset_fqn=sample_asset.fullyQualifiedName,
            asset_type=sample_asset.asset_type,
            operation="add_tag",
            success=False,
            error="Tag not found",
        )
        assert result.success is False
        assert result.error == "Tag not found"

    def test_skipped_result(self, sample_asset):
        result = EnrichmentResult(
            asset_fqn=sample_asset.fullyQualifiedName,
            asset_type=sample_asset.asset_type,
            operation="add_description",
            success=True,
            skipped=True,
            skip_reason="already_has_description",
        )
        assert result.skipped is True
        assert result.skip_reason == "already_has_description"


# ---------------------------------------------------------------------------
# MetadataEnricher – dry-run mode
# ---------------------------------------------------------------------------

class TestMetadataEnricherDryRun:
    """Verify that no PATCH calls are made when dry_run=True."""

    def test_add_description_dry_run_skips_patch(self, agent_config, mock_logger, sample_asset):
        enricher, client = make_enricher(agent_config, mock_logger, dry_run=True)
        result = enricher.add_description(sample_asset, "Test description")
        client.patch.assert_not_called()
        assert result.skipped is True
        assert result.success is True

    def test_add_tag_dry_run_skips_patch(self, agent_config, mock_logger, sample_asset):
        enricher, client = make_enricher(agent_config, mock_logger, dry_run=True)
        result = enricher.add_tag(sample_asset, "PII.Sensitive")
        client.patch.assert_not_called()
        assert result.skipped is True

    def test_set_owner_dry_run_skips_patch(self, agent_config, mock_logger, sample_asset):
        enricher, client = make_enricher(agent_config, mock_logger, dry_run=True)
        # _resolve_owner_reference makes a GET to look up the owner entity; mock it
        client.get.return_value = make_api_response({
            "id": "team-uuid-001",
            "type": "team",
            "name": "data_engineering",
            "fullyQualifiedName": "data_engineering",
        })
        result = enricher.set_owner(sample_asset, "data_engineering", "team")
        client.patch.assert_not_called()
        assert result.skipped is True


# ---------------------------------------------------------------------------
# MetadataEnricher – add_description (live mode)
# ---------------------------------------------------------------------------

class TestMetadataEnricherAddDescription:
    def test_sends_patch_with_description(self, agent_config, mock_logger, sample_asset):
        enricher, client = make_enricher(agent_config, mock_logger)
        client.patch.return_value = make_api_response({"id": sample_asset.id})

        result = enricher.add_description(sample_asset, "Order transactions table")

        client.patch.assert_called_once()
        call_args = client.patch.call_args
        patch_ops = call_args[1].get("json_data") or call_args[0][1]
        assert any(op.get("path") == "/description" for op in patch_ops)

    def test_skips_if_asset_already_has_description(self, agent_config, mock_logger):
        enricher, client = make_enricher(agent_config, mock_logger)
        data = make_api_table_response(description="Existing description")
        asset = DiscoveredAsset.from_api_response(data, AssetType.TABLES)

        result = enricher.add_description(asset, "New description", overwrite=False)

        client.patch.assert_not_called()
        assert result.skipped is True

    def test_overwrites_existing_description_when_flag_set(self, agent_config, mock_logger):
        enricher, client = make_enricher(agent_config, mock_logger)
        data = make_api_table_response(description="Old description")
        asset = DiscoveredAsset.from_api_response(data, AssetType.TABLES)

        client.patch.return_value = make_api_response({"id": asset.id})
        result = enricher.add_description(asset, "New description", overwrite=True)

        client.patch.assert_called_once()
        assert result.success is True


# ---------------------------------------------------------------------------
# MetadataEnricher – add_tag (live mode)
# ---------------------------------------------------------------------------

class TestMetadataEnricherAddTag:
    def test_sends_patch_with_tag(self, agent_config, mock_logger, sample_asset):
        enricher, client = make_enricher(agent_config, mock_logger)
        client.patch.return_value = make_api_response({"id": sample_asset.id})

        enricher.add_tag(sample_asset, "PII.Sensitive")

        client.patch.assert_called_once()
        call_args = client.patch.call_args
        patch_ops = call_args[1].get("json_data") or call_args[0][1]
        assert any("PII.Sensitive" in str(op) for op in patch_ops)

    def test_skips_if_tag_already_present(self, agent_config, mock_logger):
        enricher, client = make_enricher(agent_config, mock_logger)
        data = make_api_table_response(tags=[
            {"tagFQN": "PII.Sensitive", "labelType": "Manual", "state": "Confirmed", "source": "Classification"}
        ])
        asset = DiscoveredAsset.from_api_response(data, AssetType.TABLES)

        result = enricher.add_tag(asset, "PII.Sensitive")

        client.patch.assert_not_called()
        assert result.skipped is True


# ---------------------------------------------------------------------------
# MetadataEnricher – add_tags (batch)
# ---------------------------------------------------------------------------

class TestMetadataEnricherAddTags:
    def test_returns_one_result_per_tag(self, agent_config, mock_logger, sample_asset):
        enricher, client = make_enricher(agent_config, mock_logger)
        client.patch.return_value = make_api_response({"id": sample_asset.id})

        results = enricher.add_tags(sample_asset, ["PII.Sensitive", "Tier.Tier1"])

        assert len(results) == 2
