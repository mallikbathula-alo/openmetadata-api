"""Runner for ThoughtSpot to OpenMetadata lineage ingestion."""

from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .models import DataModelLineage, LiveboardResult, RunSummary, SourceTableRef, ThoughtSpotObject, TMLDocument
from .openmetadata import OpenMetadataLineageAccess
from .settings import ThoughtSpotLineageSettings
from .thoughtspot import ThoughtSpotClient
from .tml import (
    candidate_table_fqns,
    extract_data_model_lineage,
    extract_liveboard_data_model_ids,
    extract_model_table_refs,
    extract_source_tables,
)


SETTINGS_VERSION = "thoughtspot-lineage-v1"
LIVEBOARD_TML_BATCH_SIZE = 20
DEFAULT_CERTIFIED_MODEL_TAG = "Certified Model"
CERTIFIED_MODEL_TAG_ALIASES = {
    "certifymodel": ["Certified Model"],
    "certifedmodel": ["Certified Model"],
}


class ThoughtSpotLineageRunner:
    """Coordinate ThoughtSpot metadata extraction and OpenMetadata lineage writes."""

    def __init__(
        self,
        settings: ThoughtSpotLineageSettings,
        ts: ThoughtSpotClient | None = None,
        om: OpenMetadataLineageAccess | None = None,
    ):
        self._settings = settings
        self._ts = ts or ThoughtSpotClient.from_settings(settings)
        self._om = om or OpenMetadataLineageAccess.from_env()

    def close(self) -> None:
        self._ts.close()
        self._om.close()

    def run(self, liveboard_ids: Iterable[str] | None = None, limit: int | None = None) -> RunSummary:
        liveboards = self._load_liveboards(liveboard_ids, limit)
        summary = RunSummary(dry_run=self._settings.dry_run, liveboards_seen=len(liveboards))
        audit = AuditStore(self._settings.audit_file)
        progress = LiveboardProgressLog(self._settings.progress_log_file)
        plan_writer = PlanWriter(self._settings.plan_file)
        settings_hash = settings_fingerprint(self._settings)

        service_created = self._ensure_service(summary)

        max_workers = max(1, self._settings.concurrency)
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(self._process_liveboard, liveboard, audit, settings_hash): liveboard
                for liveboard in liveboards
            }
            for future in as_completed(futures):
                result, plan = future.result()
                plan_writer.record(plan)
                progress.record(result)
                summary.liveboards.append(result.to_dict())
                if result.status == "audit_skipped":
                    summary.liveboards_skipped_audit += 1
                    continue
                summary.liveboards_processed += 1 if result.status in {"processed", "error"} else 0
                summary.data_models_parsed += result.data_models_parsed
                summary.source_tables_parsed += result.source_tables_parsed
                summary.om_tables_matched += result.om_tables_matched
                summary.om_tables_missing += result.om_tables_missing
                summary.lineage_operations_planned += result.lineage_operations_planned
                summary.lineage_operations_applied += result.lineage_operations_applied
                if result.errors:
                    summary.errors.append({"liveboard_id": result.liveboard_id, "error": "; ".join(result.errors)})
                for key in ("dashboard_assets_planned", "dashboard_assets_applied", "data_model_assets_planned", "data_model_assets_applied"):
                    setattr(summary, key, getattr(summary, key) + int(plan.get(key, 0)))

        if service_created:
            if self._settings.dry_run:
                summary.dashboard_assets_planned += 1
            else:
                summary.dashboard_assets_applied += 1
        return summary

    def run_models(
        self,
        model_ids: Iterable[str] | None = None,
        *,
        model_tag: str | None = None,
        limit: int | None = None,
        liveboard_scan_limit: int | None = None,
    ) -> RunSummary:
        """Run lineage ingestion starting from ThoughtSpot models."""

        model_objects = self._load_models(model_ids, model_tag=model_tag, limit=limit)
        if not model_objects:
            return RunSummary(dry_run=self._settings.dry_run, data_models_parsed=0)

        liveboards = self._load_liveboards(None, liveboard_scan_limit, include_details=False)
        liveboard_refs = self._build_liveboard_model_ref_index(liveboards)

        summary = RunSummary(
            dry_run=self._settings.dry_run,
            liveboards_seen=len(liveboards),
            data_models_parsed=len(model_objects),
        )
        plan_writer = PlanWriter(self._settings.plan_file)
        service_created = self._ensure_service(summary)

        for model_object in model_objects:
            model_plan = self._process_model(model_object, liveboards, liveboard_refs)
            plan_writer.record(model_plan)
            summary.models.append(model_plan)
            summary.source_tables_parsed += len(model_plan.get("source_tables") or [])
            summary.om_tables_matched += len(model_plan.get("matched_tables") or [])
            summary.om_tables_missing += len(model_plan.get("missing_tables") or [])
            summary.lineage_operations_planned += int(model_plan.get("lineage_operations_planned", 0))
            summary.lineage_operations_applied += int(model_plan.get("lineage_operations_applied", 0))
            summary.data_model_assets_planned += int(model_plan.get("data_model_assets_planned", 0))
            summary.data_model_assets_applied += int(model_plan.get("data_model_assets_applied", 0))
            summary.dashboard_assets_planned += int(model_plan.get("dashboard_assets_planned", 0))
            summary.dashboard_assets_applied += int(model_plan.get("dashboard_assets_applied", 0))
            summary.liveboards_processed += len(model_plan.get("associated_liveboards") or [])
            if model_plan.get("errors"):
                summary.errors.append(
                    {"model_id": model_plan.get("model_id", ""), "error": "; ".join(model_plan["errors"])}
                )

        if service_created:
            if self._settings.dry_run:
                summary.dashboard_assets_planned += 1
            else:
                summary.dashboard_assets_applied += 1
        return summary

    def _load_liveboards(
        self,
        liveboard_ids: Iterable[str] | None,
        limit: int | None,
        *,
        include_details: bool = True,
    ) -> list[ThoughtSpotObject]:
        requested = [item.strip() for item in liveboard_ids or [] if item.strip()]
        liveboards = self._ts.search_metadata("LIVEBOARD", requested or None, include_details=include_details, limit=limit)
        if limit is not None:
            return liveboards[:limit]
        return liveboards

    def _load_models(
        self,
        model_ids: Iterable[str] | None,
        *,
        model_tag: str | None,
        limit: int | None,
    ) -> list[ThoughtSpotObject]:
        requested = [item.strip() for item in model_ids or [] if item.strip()]
        model_tags = _parse_model_tags(model_tag)
        if model_tags and not requested:
            models = self._load_models_by_tags(model_tags, limit=limit)
        else:
            models = self._ts.search_metadata("LOGICAL_TABLE", requested or None, include_details=True, limit=limit)
            if model_tags:
                models = _filter_models_with_loaded_tags(models, model_tags)
        if limit is not None:
            return models[:limit]
        return models

    def _load_models_by_tags(self, model_tags: list[str], *, limit: int | None) -> list[ThoughtSpotObject]:
        models_by_id: dict[str, ThoughtSpotObject] = {}
        for model_tag in model_tags:
            for model in self._load_models_for_single_tag(model_tag, limit=limit):
                if model.identifier:
                    models_by_id[model.identifier] = model
                if limit is not None and len(models_by_id) >= limit:
                    return list(models_by_id.values())[:limit]
        return list(models_by_id.values())

    def _load_models_for_single_tag(self, model_tag: str, *, limit: int | None) -> list[ThoughtSpotObject]:
        tag_identifiers = self._ts.resolve_tag_identifiers([model_tag])
        models = self._ts.search_metadata(
            "LOGICAL_TABLE",
            include_details=True,
            limit=limit,
            tag_identifiers=tag_identifiers,
        )
        if models:
            return _annotate_models_with_discovery_tag(models, model_tag)

        if tag_identifiers != [model_tag]:
            models = self._ts.search_metadata(
                "LOGICAL_TABLE",
                include_details=True,
                limit=limit,
                tag_identifiers=[model_tag],
            )
            if models:
                return _annotate_models_with_discovery_tag(models, model_tag)

        fallback_models = self._ts.search_metadata("LOGICAL_TABLE", include_details=True, limit=limit)
        return _filter_models_with_loaded_tags(fallback_models, [model_tag])

    def _ensure_service(self, summary: RunSummary) -> bool:
        if not self._settings.create_dashboard_assets:
            return False
        _, changed = self._om.ensure_dashboard_service(
            service_name=self._settings.ts_service_name,
            display_name=self._settings.ts_service_name,
            description="ThoughtSpot dashboard service used for custom BI lineage ingestion.",
            dry_run=self._settings.dry_run,
            refresh_existing=self._settings.refresh_existing_assets,
        )
        return changed

    def _process_liveboard(
        self,
        liveboard: ThoughtSpotObject,
        audit: "AuditStore",
        settings_hash: str,
    ) -> tuple[LiveboardResult, dict]:
        result = LiveboardResult(
            liveboard_id=liveboard.identifier,
            liveboard_name=liveboard.name,
            status="processed",
        )
        plan: dict = {
            "liveboard_id": liveboard.identifier,
            "liveboard_name": liveboard.name,
            "dashboard_assets_planned": 0,
            "dashboard_assets_applied": 0,
            "data_model_assets_planned": 0,
            "data_model_assets_applied": 0,
            "data_models": [],
            "missing_table_candidates": [],
        }

        try:
            liveboard_doc = self._fetch_single_tml(liveboard.identifier)
            data_model_ids = extract_liveboard_data_model_ids(liveboard_doc.document)
            result.data_model_ids = data_model_ids
            if not data_model_ids:
                raise ValueError("No ThoughtSpot data model or worksheet identifiers found in Liveboard TML")

            data_models = self._fetch_data_models(data_model_ids)
            result.data_models_parsed = len(data_models)
            result.source_tables_parsed = sum(len(item.source_tables) for item in data_models)
            plan_hash = plan_fingerprint(
                {
                    "liveboard_id": liveboard.identifier,
                    "data_model_ids": data_model_ids,
                    "source_tables": [
                        {
                            "data_model_id": item.identifier,
                            "source_tables": [asdict(ref) for ref in item.source_tables],
                        }
                        for item in data_models
                    ],
                }
            )

            if self._settings.skip_completed and audit.is_completed(liveboard.identifier, plan_hash, settings_hash):
                result.status = "audit_skipped"
                return result, plan

            service_name = self._settings.ts_service_name
            dashboard_name = entity_name(liveboard.identifier, liveboard.name)
            dashboard_fqn = f"{service_name}.{dashboard_name}"
            data_model_fqns: list[str] = []
            data_model_entities: dict[str, dict] = {}
            matched_table_entities: dict[str, dict] = {}

            for data_model in data_models:
                data_model_name = entity_name(data_model.identifier, data_model.name)
                data_model_fqn = f"{service_name}.{data_model_name}"
                data_model_entity, changed = self._ensure_data_model(data_model_name, data_model)
                data_model_fqns.append((data_model_entity or {}).get("fullyQualifiedName") or data_model_fqn)
                if changed:
                    plan["data_model_assets_planned" if self._settings.dry_run else "data_model_assets_applied"] += 1
                if data_model_entity:
                    data_model_entities[data_model.identifier] = data_model_entity

                data_model_plan = {
                    "data_model_id": data_model.identifier,
                    "data_model_name": data_model.name,
                    "data_model_fqn": data_model_fqn,
                    "source_tables": [],
                    "matched_tables": [],
                    "missing_tables": [],
                }
                for ref in data_model.source_tables:
                    candidates = candidate_table_fqns(
                        ref,
                        self._settings.db_service_prefixes,
                        self._settings.schema_aliases,
                    )
                    table_fqn, table_entity = self._resolve_om_table(candidates)
                    data_model_plan["source_tables"].append(asdict(ref))
                    if table_entity and table_fqn:
                        matched_table_entities[table_fqn] = table_entity
                        data_model_plan["matched_tables"].append(table_fqn)
                    else:
                        result.om_tables_missing += 1
                        result.missing_table_candidates.extend(candidates)
                        plan["missing_table_candidates"].extend(candidates)
                        data_model_plan["missing_tables"].append(candidates)
                plan["data_models"].append(data_model_plan)

            result.om_tables_matched = len(matched_table_entities)
            dashboard_entity, dashboard_changed = self._ensure_dashboard(
                liveboard=liveboard,
                dashboard_name=dashboard_name,
                data_model_fqns=data_model_fqns,
            )
            if dashboard_changed:
                plan["dashboard_assets_planned" if self._settings.dry_run else "dashboard_assets_applied"] += 1

            lineage_planned, lineage_applied, lineage_errors = self._apply_lineage(
                dashboard_entity=dashboard_entity,
                data_models=data_models,
                data_model_entities=data_model_entities,
                matched_table_entities=matched_table_entities,
            )
            result.lineage_operations_planned = lineage_planned
            result.lineage_operations_applied = lineage_applied
            result.errors.extend(lineage_errors)
            result.status = "error" if result.errors else "processed"
            audit.record(
                liveboard_id=liveboard.identifier,
                plan_hash=plan_hash,
                settings_hash=settings_hash,
                status="error" if result.errors else "success",
                dry_run=self._settings.dry_run,
                data_models=result.data_models_parsed,
                source_tables=result.source_tables_parsed,
                lineage_operations=result.lineage_operations_applied,
                error="; ".join(result.errors) if result.errors else None,
            )
            return result, plan
        except Exception as exc:
            result.status = "error"
            result.errors.append(str(exc))
            audit.record(
                liveboard_id=liveboard.identifier,
                plan_hash="error",
                settings_hash=settings_hash,
                status="error",
                dry_run=self._settings.dry_run,
                error=str(exc),
            )
            return result, plan

    def _fetch_single_tml(self, identifier: str) -> TMLDocument:
        docs = self._ts.export_tml([identifier], export_associated=self._settings.include_associated_tml)
        if not docs:
            raise ValueError(f"ThoughtSpot TML export returned no document for {identifier}")
        doc = docs[0]
        if not doc.identifier:
            return TMLDocument(
                identifier=identifier,
                name=doc.name or identifier,
                object_type=doc.object_type,
                document=doc.document,
                raw=doc.raw,
            )
        return doc

    def _fetch_data_models(self, identifiers: list[str]) -> list[DataModelLineage]:
        docs = self._ts.export_tml_metadata(
            [{"type": "LOGICAL_TABLE", "identifier": item} for item in identifiers],
            export_associated=False,
        )
        data_models: list[DataModelLineage] = []
        for index, doc in enumerate(docs):
            if not doc.identifier and index < len(identifiers):
                doc = TMLDocument(
                    identifier=identifiers[index],
                    name=doc.name or identifiers[index],
                    object_type=doc.object_type,
                    document=doc.document,
                    raw=doc.raw,
                )
            lineage = extract_data_model_lineage(doc, fallback_host=self._ts.host)
            source_tables = list(lineage.source_tables)
            associated_refs = extract_model_table_refs(doc.document)
            if associated_refs:
                associated_docs = self._ts.export_tml_metadata(
                    [{"type": "LOGICAL_TABLE", "identifier": item} for item in associated_refs],
                    export_associated=False,
                )
                for associated_doc in associated_docs:
                    for source_ref in extract_source_tables(associated_doc.document):
                        _append_source_ref(source_tables, source_ref)
            data_models.append(
                DataModelLineage(
                    identifier=lineage.identifier,
                    name=lineage.name,
                    columns=lineage.columns,
                    source_tables=source_tables,
                    source_url=lineage.source_url,
                )
            )
        return data_models

    def _fetch_data_model(self, identifier: str) -> DataModelLineage:
        models = self._fetch_data_models([identifier])
        if not models:
            raise ValueError(f"ThoughtSpot TML export returned no model document for {identifier}")
        return models[0]

    def _build_liveboard_model_ref_index(
        self,
        liveboards: list[ThoughtSpotObject],
    ) -> dict[str, list[ThoughtSpotObject]]:
        refs: dict[str, list[ThoughtSpotObject]] = {}
        for batch_start in range(0, len(liveboards), LIVEBOARD_TML_BATCH_SIZE):
            batch = liveboards[batch_start : batch_start + LIVEBOARD_TML_BATCH_SIZE]
            descriptors = [{"type": "LIVEBOARD", "identifier": liveboard.identifier} for liveboard in batch]
            try:
                docs = self._ts.export_tml_metadata(descriptors, export_associated=False)
            except Exception:
                docs = []
                for liveboard in batch:
                    try:
                        docs.extend(self._ts.export_tml_metadata([{"type": "LIVEBOARD", "identifier": liveboard.identifier}]))
                    except Exception:
                        continue

            liveboards_by_id = {liveboard.identifier: liveboard for liveboard in batch}
            for index, doc in enumerate(docs):
                liveboard = liveboards_by_id.get(doc.identifier)
                if not liveboard and index < len(batch):
                    liveboard = batch[index]
                if not liveboard:
                    continue
                for model_ref in extract_liveboard_data_model_ids(doc.document):
                    refs.setdefault(model_ref, [])
                    if liveboard.identifier not in {item.identifier for item in refs[model_ref]}:
                        refs[model_ref].append(liveboard)
        return refs

    def _process_model(
        self,
        model_object: ThoughtSpotObject,
        liveboards: list[ThoughtSpotObject],
        liveboard_refs: dict[str, list[ThoughtSpotObject]],
    ) -> dict:
        model_id = model_object.identifier
        plan: dict = {
            "model_id": model_id,
            "model_name": model_object.name,
            "model_tags": _object_tags(model_object),
            "data_model_assets_planned": 0,
            "data_model_assets_applied": 0,
            "dashboard_assets_planned": 0,
            "dashboard_assets_applied": 0,
            "source_tables": [],
            "matched_tables": [],
            "missing_tables": [],
            "associated_liveboards": [],
            "lineage_operations_planned": 0,
            "lineage_operations_applied": 0,
            "errors": [],
        }

        try:
            data_model = self._fetch_data_model(model_id)
            model_name = entity_name(data_model.identifier, data_model.name)
            data_model_entity, data_model_changed = self._ensure_data_model(model_name, data_model)
            if data_model_changed:
                plan["data_model_assets_planned" if self._settings.dry_run else "data_model_assets_applied"] += 1

            matched_table_entities: dict[str, dict] = {}
            for ref in data_model.source_tables:
                candidates = candidate_table_fqns(
                    ref,
                    self._settings.db_service_prefixes,
                    self._settings.schema_aliases,
                )
                table_fqn, table_entity = self._resolve_om_table(candidates)
                plan["source_tables"].append(asdict(ref))
                if table_entity and table_fqn:
                    matched_table_entities[table_fqn] = table_entity
                    plan["matched_tables"].append(table_fqn)
                else:
                    plan["missing_tables"].append(candidates)

            associated_liveboards = _dedupe_liveboards(
                (liveboard_refs.get(model_id) or [])
                + (liveboard_refs.get(data_model.name) or [])
                + (liveboard_refs.get(model_object.name) or [])
            )
            for liveboard in associated_liveboards:
                dashboard_name = entity_name(liveboard.identifier, liveboard.name)
                data_model_fqn = (data_model_entity or {}).get("fullyQualifiedName") or (
                    f"{self._settings.ts_service_name}.{model_name}"
                )
                dashboard_entity, dashboard_changed = self._ensure_dashboard(
                    liveboard=liveboard,
                    dashboard_name=dashboard_name,
                    data_model_fqns=[data_model_fqn],
                )
                if dashboard_changed:
                    plan["dashboard_assets_planned" if self._settings.dry_run else "dashboard_assets_applied"] += 1
                plan["associated_liveboards"].append(
                    {
                        "liveboard_id": liveboard.identifier,
                        "liveboard_name": liveboard.name,
                        "dashboard_fqn": f"{self._settings.ts_service_name}.{dashboard_name}",
                    }
                )

                plan["lineage_operations_planned"] += 1
                if not self._settings.dry_run:
                    if dashboard_entity and data_model_entity:
                        self._om.add_lineage(
                            from_entity_id=data_model_entity["id"],
                            from_entity_type="dashboardDataModel",
                            to_entity_id=dashboard_entity["id"],
                            to_entity_type="dashboard",
                            description="ThoughtSpot Liveboard consumes this certified model.",
                        )
                        plan["lineage_operations_applied"] += 1
                    else:
                        plan["errors"].append(f"Missing OM entity for model/liveboard edge {model_id} -> {liveboard.identifier}")

            for table_fqn, table_entity in matched_table_entities.items():
                plan["lineage_operations_planned"] += 1
                if not self._settings.dry_run:
                    if data_model_entity:
                        self._om.add_lineage(
                            from_entity_id=table_entity["id"],
                            from_entity_type="table",
                            to_entity_id=data_model_entity["id"],
                            to_entity_type="dashboardDataModel",
                            description="ThoughtSpot certified model uses this warehouse table.",
                        )
                        plan["lineage_operations_applied"] += 1
                    else:
                        plan["errors"].append(f"Missing OM data model entity for table edge {table_fqn} -> {model_id}")
        except Exception as exc:
            plan["errors"].append(str(exc))
        return plan

    def _ensure_data_model(
        self,
        data_model_name: str,
        data_model: DataModelLineage,
    ) -> tuple[dict | None, bool]:
        service_name = self._settings.ts_service_name
        if not self._settings.create_dashboard_assets:
            return self._om.get_dashboard_data_model(f"{service_name}.{data_model_name}"), False
        return self._om.ensure_dashboard_data_model(
            service_name=service_name,
            data_model_name=data_model_name,
            display_name=data_model.name,
            description=f"ThoughtSpot data model imported for BI lineage: {data_model.name}",
            source_url=data_model.source_url,
            columns=data_model.columns,
            dry_run=self._settings.dry_run,
            refresh_existing=self._settings.refresh_existing_assets,
        )

    def _ensure_dashboard(
        self,
        *,
        liveboard: ThoughtSpotObject,
        dashboard_name: str,
        data_model_fqns: list[str],
    ) -> tuple[dict | None, bool]:
        service_name = self._settings.ts_service_name
        if not self._settings.create_dashboard_assets:
            return self._om.get_dashboard(f"{service_name}.{dashboard_name}"), False
        return self._om.ensure_dashboard(
            service_name=service_name,
            dashboard_name=dashboard_name,
            display_name=liveboard.name,
            description=liveboard.description,
            source_url=liveboard.source_url,
            data_model_fqns=data_model_fqns,
            dry_run=self._settings.dry_run,
            refresh_existing=self._settings.refresh_existing_assets,
        )

    def _resolve_om_table(self, candidates: list[str]) -> tuple[str | None, dict | None]:
        for candidate in candidates:
            table = self._om.get_table(candidate)
            if table:
                return candidate, table
        return None, None

    def _apply_lineage(
        self,
        *,
        dashboard_entity: dict | None,
        data_models: list[DataModelLineage],
        data_model_entities: dict[str, dict],
        matched_table_entities: dict[str, dict],
    ) -> tuple[int, int, list[str]]:
        planned = 0
        applied = 0
        errors: list[str] = []

        for data_model in data_models:
            data_model_entity = data_model_entities.get(data_model.identifier)
            matched_fqns = []
            for ref in data_model.source_tables:
                for candidate in candidate_table_fqns(
                    ref,
                    self._settings.db_service_prefixes,
                    self._settings.schema_aliases,
                ):
                    if candidate in matched_table_entities:
                        matched_fqns.append(candidate)
                        break
            for table_fqn in sorted(set(matched_fqns)):
                planned += 1
                if self._settings.dry_run:
                    continue
                if not data_model_entity:
                    errors.append(f"Missing OpenMetadata data model entity for {data_model.identifier}")
                    continue
                table_entity = matched_table_entities[table_fqn]
                try:
                    self._om.add_lineage(
                        from_entity_id=table_entity["id"],
                        from_entity_type="table",
                        to_entity_id=data_model_entity["id"],
                        to_entity_type="dashboardDataModel",
                        description="ThoughtSpot data model uses this warehouse table.",
                    )
                    applied += 1
                except Exception as exc:
                    errors.append(f"{table_fqn} -> {data_model.identifier}: {exc}")

            planned += 1
            if self._settings.dry_run:
                continue
            if not dashboard_entity:
                errors.append("Missing OpenMetadata dashboard entity")
                continue
            if not data_model_entity:
                errors.append(f"Missing OpenMetadata data model entity for {data_model.identifier}")
                continue
            try:
                self._om.add_lineage(
                    from_entity_id=data_model_entity["id"],
                    from_entity_type="dashboardDataModel",
                    to_entity_id=dashboard_entity["id"],
                    to_entity_type="dashboard",
                    description="ThoughtSpot Liveboard consumes this data model.",
                )
                applied += 1
            except Exception as exc:
                errors.append(f"{data_model.identifier} -> dashboard: {exc}")

        return planned, applied, errors


def read_liveboard_ids(liveboard_file: str | None, liveboard_arg: str | None) -> list[str]:
    ids: list[str] = []
    if liveboard_arg:
        ids.extend(item.strip() for item in liveboard_arg.split(",") if item.strip())
    if liveboard_file:
        path = Path(liveboard_file).expanduser()
        with path.open() as handle:
            ids.extend(line.strip() for line in handle if line.strip() and not line.strip().startswith("#"))
    return ids


def read_model_ids(model_file: str | None, model_arg: str | None) -> list[str]:
    return read_liveboard_ids(model_file, model_arg)


def entity_name(identifier: str, fallback_name: str) -> str:
    if identifier:
        return _clean_entity_name(identifier)
    return _clean_entity_name(fallback_name)


def _clean_entity_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    cleaned = cleaned.strip("._-")
    return cleaned or "unnamed"


def _append_source_ref(values: list[SourceTableRef], value: SourceTableRef) -> None:
    key = (value.connection, value.database, value.schema, value.table)
    if key not in {(item.connection, item.database, item.schema, item.table) for item in values}:
        values.append(value)


def _object_tags(obj: ThoughtSpotObject) -> list[str]:
    tags: list[str] = []
    for raw_tags in (
        obj.raw.get("tags"),
        obj.raw.get("tag_names"),
        obj.raw.get("tagHeaders"),
        obj.raw.get("_discovered_by_tags"),
    ):
        if isinstance(raw_tags, str):
            _append_unique(tags, raw_tags)
            continue
        if not isinstance(raw_tags, list):
            continue
        for tag in raw_tags:
            if isinstance(tag, str):
                _append_unique(tags, tag)
            elif isinstance(tag, dict):
                for key in ("name", "displayName", "tag_name", "tagName", "fullyQualifiedName"):
                    value = tag.get(key)
                    if isinstance(value, str) and value.strip():
                        _append_unique(tags, value.strip())
                        break
    return tags


def _object_has_tag(obj: ThoughtSpotObject, tag: str) -> bool:
    wanted = _normalize_tag(tag)
    return any(_normalize_tag(item) == wanted for item in _object_tags(obj))


def _filter_models_with_loaded_tags(models: list[ThoughtSpotObject], model_tags: list[str]) -> list[ThoughtSpotObject]:
    if not model_tags:
        return models
    if not any(_object_tags(model) for model in models):
        return []
    return [model for model in models if any(_object_has_tag(model, tag) for tag in model_tags)]


def _parse_model_tags(value: str | None) -> list[str]:
    if not value:
        return []
    tags: list[str] = []
    for item in (part.strip() for part in value.split(",") if part.strip()):
        _append_unique(tags, item)
        for alias in CERTIFIED_MODEL_TAG_ALIASES.get(_normalize_tag(item), []):
            _append_unique(tags, alias)
    return tags


def _append_unique(values: list[str], value: str) -> None:
    if _normalize_tag(value) not in {_normalize_tag(item) for item in values}:
        values.append(value)


def _annotate_models_with_discovery_tag(
    models: list[ThoughtSpotObject],
    model_tag: str,
) -> list[ThoughtSpotObject]:
    for model in models:
        raw_tags = model.raw.setdefault("_discovered_by_tags", [])
        if isinstance(raw_tags, list):
            _append_unique(raw_tags, model_tag)
    return models


def _normalize_tag(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _dedupe_liveboards(liveboards: list[ThoughtSpotObject]) -> list[ThoughtSpotObject]:
    seen: set[str] = set()
    deduped: list[ThoughtSpotObject] = []
    for liveboard in liveboards:
        if not liveboard.identifier or liveboard.identifier in seen:
            continue
        seen.add(liveboard.identifier)
        deduped.append(liveboard)
    return deduped


def plan_fingerprint(value: dict) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    import hashlib

    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def settings_fingerprint(settings: ThoughtSpotLineageSettings) -> str:
    return plan_fingerprint(
        {
            "version": SETTINGS_VERSION,
            "ts_service_name": settings.ts_service_name,
            "db_service_prefixes": settings.db_service_prefixes,
            "create_dashboard_assets": settings.create_dashboard_assets,
            "refresh_existing_assets": settings.refresh_existing_assets,
            "include_associated_tml": settings.include_associated_tml,
            "schema_aliases": settings.schema_aliases,
        }
    )


@dataclass(frozen=True)
class AuditRecord:
    timestamp: str
    liveboard_id: str
    plan_hash: str
    settings_hash: str
    status: str
    dry_run: bool
    data_models: int = 0
    source_tables: int = 0
    lineage_operations: int = 0
    error: str | None = None


class AuditStore:
    """Thread-safe append-only audit store keyed by liveboard and plan hash."""

    def __init__(self, path: str | Path):
        self._path = Path(path).expanduser()
        self._lock = threading.Lock()
        self._completed: set[tuple[str, str, str]] = set()
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        with self._path.open() as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    record = AuditRecord(**data)
                except (TypeError, json.JSONDecodeError):
                    continue
                if record.status == "success" and not record.dry_run:
                    self._completed.add((record.liveboard_id, record.plan_hash, record.settings_hash))

    def is_completed(self, liveboard_id: str, plan_hash: str, settings_hash: str) -> bool:
        return (liveboard_id, plan_hash, settings_hash) in self._completed

    def record(
        self,
        *,
        liveboard_id: str,
        plan_hash: str,
        settings_hash: str,
        status: str,
        dry_run: bool,
        data_models: int = 0,
        source_tables: int = 0,
        lineage_operations: int = 0,
        error: str | None = None,
    ) -> None:
        record = AuditRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            liveboard_id=liveboard_id,
            plan_hash=plan_hash,
            settings_hash=settings_hash,
            status=status,
            dry_run=dry_run,
            data_models=data_models,
            source_tables=source_tables,
            lineage_operations=lineage_operations,
            error=error,
        )
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as handle:
                handle.write(json.dumps(asdict(record), sort_keys=True) + "\n")
            if record.status == "success" and not record.dry_run:
                self._completed.add((record.liveboard_id, record.plan_hash, record.settings_hash))


class LiveboardProgressLog:
    """Human-readable per-liveboard progress log."""

    def __init__(self, path: str | Path | None):
        self._path = Path(path).expanduser() if path else None
        self._lock = threading.Lock()

    def record(self, result: LiveboardResult) -> None:
        if not self._path:
            return
        block = (
            f"Liveboard name: {result.liveboard_name}\n"
            f"Liveboard id: {result.liveboard_id}\n"
            f"    - Data models parsed: {result.data_models_parsed}\n"
            f"    - Source tables parsed: {result.source_tables_parsed}\n"
            f"    - OM tables matched: {result.om_tables_matched}\n"
            f"    - OM tables missing: {result.om_tables_missing}\n"
            f"    - Lineage operations planned: {result.lineage_operations_planned}\n"
            f"    - Lineage operations applied: {result.lineage_operations_applied}\n"
            f"    - Errors: {len(result.errors)}\n\n"
        )
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as handle:
                handle.write(block)


class PlanWriter:
    """Thread-safe JSON plan writer."""

    def __init__(self, path: str | Path | None):
        self._path = Path(path).expanduser() if path else None
        self._lock = threading.Lock()
        self._plans: list[dict] = []

    def record(self, plan: dict) -> None:
        if not self._path:
            return
        with self._lock:
            self._plans.append(plan)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("w") as handle:
                json.dump({"generated_at": datetime.now(timezone.utc).isoformat(), "liveboards": self._plans}, handle, indent=2)


def print_summary(summary: RunSummary, output_json: bool = False) -> None:
    data = summary.to_dict()
    if output_json:
        print(json.dumps(data, indent=2))
        return
    print("ThoughtSpot lineage ingestion complete")
    print(f"  Dry run: {data['dry_run']}")
    print(f"  Liveboards seen: {data['liveboards_seen']}")
    print(f"  Liveboards processed: {data['liveboards_processed']}")
    print(f"  Liveboards skipped by audit: {data['liveboards_skipped_audit']}")
    print(f"  Data models parsed: {data['data_models_parsed']}")
    print(f"  Source tables parsed: {data['source_tables_parsed']}")
    print(f"  OM tables matched: {data['om_tables_matched']}")
    print(f"  OM tables missing: {data['om_tables_missing']}")
    print(f"  Lineage operations planned: {data['lineage_operations_planned']}")
    print(f"  Lineage operations applied: {data['lineage_operations_applied']}")
    print(f"  Errors: {len(data['errors'])}")
