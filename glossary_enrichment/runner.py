"""Runner for standalone glossary enrichment operations."""

from __future__ import annotations

import json
from typing import Any

from .csv_loader import csv_catalog_from_dir
from .openmetadata import OpenMetadataGlossaryAccess
from .service import GlossaryDeleter, GlossaryProvisioner, skipped_provision_summary
from .settings import GlossaryEnrichmentSettings


class GlossaryEnrichmentRunner:
    """Coordinates CSV loading, glossary deletes, and glossary provisioning."""

    def __init__(self, settings: GlossaryEnrichmentSettings, om: OpenMetadataGlossaryAccess | None = None):
        self._settings = settings
        self._om = om or OpenMetadataGlossaryAccess.from_env()

    def close(self) -> None:
        self._om.close()

    def summarize(self) -> dict[str, Any]:
        csv_catalog = csv_catalog_from_dir(self._settings.glossary_csv_dir)
        live_catalog = self._om.load_live_catalog()
        return {
            "csv_terms_by_glossary": csv_catalog.summarize(),
            "live_terms_by_glossary": live_catalog.summarize(),
            "merged_terms_by_glossary": csv_catalog.merge(live_catalog).summarize(),
        }

    def provision(self) -> dict[str, Any]:
        csv_catalog = csv_catalog_from_dir(self._settings.glossary_csv_dir)
        if self._settings.dry_run:
            return skipped_provision_summary(csv_catalog, dry_run=True).to_dict()
        return GlossaryProvisioner(self._om).ensure_catalog(csv_catalog).to_dict()

    def rebuild(self, glossary_name: str) -> dict[str, Any]:
        delete_summary = GlossaryDeleter(self._om).delete_by_name(glossary_name, dry_run=self._settings.dry_run)
        provision_summary = self.provision()
        return {
            "dry_run": self._settings.dry_run,
            "glossary_name": glossary_name,
            "delete": delete_summary.to_dict(),
            "provisioning": provision_summary,
        }

    def delete_all(self, *, provision_after_delete: bool = False) -> dict[str, Any]:
        delete_summary = GlossaryDeleter(self._om).delete_all(dry_run=self._settings.dry_run)
        result: dict[str, Any] = {
            "dry_run": self._settings.dry_run,
            "delete_all": delete_summary.to_dict(),
        }
        if provision_after_delete:
            result["provisioning"] = self.provision()
        return result


def print_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, indent=2))

