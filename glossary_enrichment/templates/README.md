# OpenMetadata Glossary CSV Template

Use `openmetadata_glossary_terms_two_level_template.csv` as the analyst-facing template for OpenMetadata glossary term import.

## Intended Shape

The template is intentionally two levels:

```text
<Selected OpenMetadata Glossary>
  Revenue
    Net_Revenue
    Gross_Sales
  Customer
    New_Customer
    Returning_Customer
```

Root terms have a blank `parent`.
Child terms set `parent` to the root term name, for example `Customer`.

Do not use a fake parent such as `Governance.Customer` unless `Governance` is the actual glossary selected in the OpenMetadata import screen and the importer explicitly requires fully qualified parent names. The previous bad import shape came from treating `Governance` as an extra parent term.

## Analyst Instructions

- Keep the header unchanged.
- Replace every `TODO_*` child row with a real term before importing.
- Add more child rows under the relevant root by setting `parent` to the root term name.
- Keep root rows only once.
- Use stable API-safe names in `name*`, such as `New_Customer`.
- Use business-friendly labels in `displayName`, such as `New Customer`.
- Put formulas, grain, exclusions, and source systems in `description`.
- Use comma-separated synonyms in `synonyms`.
- Leave `relatedTerms`, `references`, and `tags` blank unless the values already exist in OpenMetadata.
- Keep `glossaryStatus` as `Draft` during analyst review.
- Use `team:Analysts` in `owner`, or replace it with the exact OM team/user owner value.

## Import Path

In OpenMetadata, open the target glossary and use its CSV import action for glossary terms.
Import this file only after placeholder `TODO_*` rows have been replaced or removed.
