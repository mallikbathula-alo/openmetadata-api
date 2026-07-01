"""Tests for SharePoint DSR classification helpers."""

from sharepoint_dsr_classification.detectors import detect_sensitive_data, local_classification
from sharepoint_dsr_classification.models import DSRClassification, SharePointDocument
from sharepoint_dsr_classification.om_publisher import document_container_name
from sharepoint_dsr_classification.runner import SharePointDSRRunner
from sharepoint_dsr_classification.settings import SharePointDSRSettings, SharePointTarget


def test_detects_email_and_ssn_as_sensitive_personal_data():
    findings = detect_sensitive_data("Contact jane@example.com with SSN 123-45-6789.")
    classification, sensitive_types, confidence = local_classification(findings)

    assert classification == "SensitivePersonalData"
    assert "Email" in sensitive_types
    assert "SSN" in sensitive_types
    assert confidence >= 0.95
    assert "[REDACTED]" in findings[0].redacted_evidence


def test_document_container_name_is_stable_and_safe():
    document = SharePointDocument(
        drive_id="drive",
        item_id="abc123456789",
        name="Customer List.xlsx",
        web_url="https://example",
        path="Shared Documents/Customer List.xlsx",
        site_url="https://tenant.sharepoint.com/sites/site",
        drive_name="Documents",
    )

    name = document_container_name(document)

    assert name.startswith("Shared_Documents_Customer_List_xlsx")
    assert name.endswith("abc123456789"[-10:])
    assert " " not in name


def test_runner_does_not_require_om_when_publish_disabled(tmp_path, monkeypatch):
    document = SharePointDocument(
        drive_id="drive",
        item_id="item-1",
        name="Report.docx",
        web_url="https://example/report.docx",
        path="Reports/Report.docx",
        site_url="https://tenant.sharepoint.com/sites/site",
        drive_name="Documents",
        e_tag="etag",
    )

    class FakeGraph:
        def iter_documents(self, target):
            yield document

        def download(self, document):
            return b"not-a-real-docx"

        def close(self):
            pass

    monkeypatch.setattr(
        "sharepoint_dsr_classification.runner.OpenMetadataAccess.from_env",
        lambda: (_ for _ in ()).throw(AssertionError("OM should not be initialized")),
    )

    settings = SharePointDSRSettings(
        targets=[SharePointTarget(site_url=document.site_url)],
        dry_run=False,
        local_only=True,
        publish_to_om=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        document_progress_log_file=str(tmp_path / "documents.log"),
        results_file=str(tmp_path / "results.jsonl"),
    )
    runner = SharePointDSRRunner(settings, graph_client=FakeGraph())
    try:
        summary = runner.run()
    finally:
        runner.close()

    assert summary["documents_classified"] == 1
    assert summary["documents_published"] == 0


def test_runner_filters_documents_by_glob(tmp_path):
    matching = SharePointDocument(
        drive_id="drive",
        item_id="item-1",
        name="Customer List.docx",
        web_url="https://example/Shared%20Documents/Reports/Customer%20List.docx",
        path="Shared Documents/Reports/Customer List.docx",
        site_url="https://tenant.sharepoint.com/sites/site",
        drive_name="Documents",
        e_tag="etag-1",
    )
    skipped = SharePointDocument(
        drive_id="drive",
        item_id="item-2",
        name="Engineering Notes.docx",
        web_url="https://example/Shared%20Documents/Engineering/Engineering%20Notes.docx",
        path="Shared Documents/Engineering/Engineering Notes.docx",
        site_url=matching.site_url,
        drive_name="Documents",
        e_tag="etag-2",
    )

    class FakeGraph:
        def iter_documents(self, target):
            yield matching
            yield skipped

        def download(self, document):
            return b"not-a-real-docx"

        def close(self):
            pass

    settings = SharePointDSRSettings(
        targets=[SharePointTarget(site_url=matching.site_url)],
        document_globs=["Shared Documents/Reports/*"],
        dry_run=False,
        local_only=True,
        publish_to_om=False,
        audit_file=str(tmp_path / "audit.jsonl"),
        document_progress_log_file=str(tmp_path / "documents.log"),
        results_file=str(tmp_path / "results.jsonl"),
    )
    runner = SharePointDSRRunner(settings, graph_client=FakeGraph())
    try:
        summary = runner.run()
    finally:
        runner.close()

    assert summary["documents_seen"] == 1
    assert summary["documents_classified"] == 1
    assert summary["details"][0]["document"] == "Shared Documents/Reports/Customer List.docx"
