"""Tests for standalone glossary enrichment."""

from glossary_enrichment.csv_loader import csv_catalog_from_dir, terms_from_csv
from glossary_enrichment.models import GlossaryCatalog, GlossaryDefinition, GlossaryTerm
from glossary_enrichment.openmetadata import OpenMetadataGlossaryAccess
from glossary_enrichment.service import GlossaryDeleter, GlossaryProvisioner


class FakeOpenMetadataGlossary:
    def __init__(self):
        self.glossaries = {}
        self.terms = {}
        self.term_payloads = []
        self.deleted = []

    def close(self):
        pass

    def list_glossaries(self):
        return list(self.glossaries.values())

    def get_glossary(self, fqn):
        return self.glossaries.get(fqn)

    def get_glossary_term(self, fqn):
        return self.terms.get(fqn)

    def create_glossary(self, name):
        if isinstance(name, GlossaryDefinition):
            name = name.name
        self.glossaries[name] = {"id": f"id-{name}", "name": name, "fullyQualifiedName": name}

    def create_glossary_term(self, term):
        glossary = term.glossary_fqn or term.fqn.split(".", 1)[0]
        fqn = f"{term.parent_fqn or glossary}.{term.name}"
        self.terms[fqn] = {"name": term.name, "fullyQualifiedName": fqn}
        self.term_payloads.append(term)

    def delete_glossary(self, glossary):
        name = glossary.get("fullyQualifiedName") or glossary.get("name")
        self.deleted.append(name)
        self.glossaries.pop(name, None)
        self.terms = {fqn: term for fqn, term in self.terms.items() if not fqn.startswith(f"{name}.")}
        return "deleted"


def test_governance_parent_csv_rows_are_first_level_glossaries(tmp_path):
    csv_path = tmp_path / "Governance_Parents.csv"
    csv_path.write_text(
        "parent,name*,displayName,description,synonyms\n"
        ',Customer_Metrics,Customer Metrics,"Customer metric definitions",\n'
    )

    catalog = csv_catalog_from_dir(tmp_path)

    assert catalog.terms == []
    assert catalog.glossaries_by_name["Customer_Metrics"].display_name == "Customer Metrics"


def test_glossary_provisioner_creates_nested_parent_terms():
    catalog = GlossaryCatalog(
        [
            GlossaryTerm(
                fqn="Revenue_Metrics.Revenue",
                name="Revenue",
                display_name="Revenue",
                description="Total monetary value of orders.",
                synonyms=("Net Revenue",),
                parent_fqn="",
                glossary_fqn="Revenue_Metrics",
                source="csv:test.csv",
            )
        ],
        [GlossaryDefinition(name="Revenue_Metrics", display_name="Revenue Metrics")],
    )
    om = FakeOpenMetadataGlossary()

    summary = GlossaryProvisioner(om).ensure_catalog(catalog)

    assert summary.glossaries_created == 1
    assert summary.terms_created == 1
    assert "Governance" not in om.glossaries
    assert "Revenue_Metrics" in om.glossaries
    assert "Revenue_Metrics.Revenue" in om.terms
    child = [term for term in om.term_payloads if term.name == "Revenue"][0]
    assert child.parent_fqn == ""
    assert child.synonyms == ("Net Revenue",)
    assert all(term.name != "Governance" for term in om.term_payloads)


def test_governance_children_parent_maps_to_parent_glossary(tmp_path):
    csv_path = tmp_path / "Governance_Children.csv"
    csv_path.write_text(
        "parent,name*,displayName,description,synonyms\n"
        'Governance.Customer_Metrics,New_Customer,New Customer,"First purchase",\n'
    )

    terms = terms_from_csv(csv_path)

    assert terms[0].fqn == "Customer_Metrics.New_Customer"
    assert terms[0].parent_fqn == ""
    assert terms[0].glossary_fqn == "Customer_Metrics"


def test_regular_csv_rows_with_empty_parent_are_skipped(tmp_path):
    csv_path = tmp_path / "PII.csv"
    csv_path.write_text(
        "parent,name*,displayName,description,synonyms\n"
        ',PII,PII,"Summary row should be skipped",\n'
        'PII,Email,Email,"A real term",Email\n'
    )

    terms = terms_from_csv(csv_path)

    assert len(terms) == 1
    assert terms[0].fqn == "PII.Email"


def test_owner_and_reviewers_are_loaded_from_csv(tmp_path):
    csv_path = tmp_path / "PII.csv"
    csv_path.write_text(
        "parent,name*,displayName,description,synonyms,reviewers,owner\n"
        'PII,Email,Email,"An email",Email,user:reviewer.one;team:DataGovernance,user:arezoo.samimi\n'
    )

    terms = terms_from_csv(csv_path)

    assert terms[0].owner == "user:arezoo.samimi"
    assert terms[0].reviewers == ("user:reviewer.one", "team:DataGovernance")


def test_create_glossary_term_uses_owners_field_not_owner():
    class FakeClient:
        def __init__(self):
            self.path = ""
            self.payload = {}

        class _Response:
            def __init__(self, data):
                self.data = data
                self.is_success = True

        def get(self, path):
            if path.endswith("/users/name/arezoo.samimi"):
                return self._Response({"id": "user-1", "type": "user", "name": "arezoo.samimi"})
            if path.endswith("/users/name/reviewer.one"):
                return self._Response({"id": "user-2", "type": "user", "name": "reviewer.one"})
            raise AssertionError(f"Unexpected lookup path: {path}")

        def post(self, path, json_data):
            self.path = path
            self.payload = json_data

    client = FakeClient()
    access = OpenMetadataGlossaryAccess(client)
    access.create_glossary_term(
        GlossaryTerm(
            fqn="PII.Email",
            name="Email",
            display_name="Email",
            description="Email address",
            owner="user:arezoo.samimi",
            reviewers=("user:reviewer.one",),
            glossary_fqn="PII",
            source="csv:PII.csv",
        )
    )

    assert client.path == "/api/v1/glossaryTerms"
    assert "owner" not in client.payload
    assert client.payload["owners"] == [{"type": "user", "id": "user-1", "name": "arezoo.samimi"}]
    assert client.payload["reviewers"] == [{"type": "user", "id": "user-2", "name": "reviewer.one"}]


def test_delete_all_glossaries_hard_deletes_every_live_glossary():
    om = FakeOpenMetadataGlossary()
    om.glossaries["Governance"] = {"id": "id-1", "name": "Governance", "fullyQualifiedName": "Governance"}
    om.glossaries["PII"] = {"id": "id-2", "name": "PII", "fullyQualifiedName": "PII"}

    summary = GlossaryDeleter(om).delete_all(dry_run=False)

    assert summary.requested == ["Governance", "PII"]
    assert summary.deleted == ["Governance", "PII"]
    assert om.glossaries == {}


def test_delete_all_glossaries_dry_run_only_lists_targets():
    om = FakeOpenMetadataGlossary()
    om.glossaries["Governance"] = {"id": "id-1", "name": "Governance", "fullyQualifiedName": "Governance"}

    summary = GlossaryDeleter(om).delete_all(dry_run=True)

    assert summary.requested == ["Governance"]
    assert summary.deleted == []
    assert "Governance" in om.glossaries
