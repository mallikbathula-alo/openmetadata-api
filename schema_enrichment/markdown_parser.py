"""Parse DBT column documentation embedded in OpenMetadata descriptions."""

from __future__ import annotations

import re

from .models import ColumnDoc


COLUMN_SECTION_RE = re.compile(r"^\s{0,3}#{0,6}\s*column\s+descriptions\s*$", re.IGNORECASE)
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
SEPARATOR_RE = re.compile(r"^\s*:?-{3,}:?\s*$")


def _split_markdown_row(line: str) -> list[str]:
    row = line.strip().strip("|")
    cells = [cell.strip() for cell in row.split("|")]
    if len(cells) > 3:
        cells = [cells[0], cells[1], " | ".join(cells[2:])]
    return cells


def _clean_cell(value: str) -> str:
    value = value.strip()
    value = re.sub(r"^`(.+)`$", r"\1", value)
    value = re.sub(r"^\*\*(.+)\*\*$", r"\1", value)
    value = value.replace("<br>", " ").replace("<br/>", " ").replace("<br />", " ")
    return re.sub(r"\s+", " ", value).strip()


def _is_separator(cells: list[str]) -> bool:
    return bool(cells) and all(not cell or SEPARATOR_RE.match(cell) for cell in cells)


def _is_section_row(cells: list[str]) -> bool:
    if len(cells) < 3:
        return False
    name, data_type, description = cells[0], cells[1], cells[2]
    return bool(name.startswith("**") and name.endswith("**") and not data_type and not description)


def extract_column_docs(description: str | None) -> list[ColumnDoc]:
    """Extract column name, type, and description rows from a DBT markdown section."""

    if not description:
        return []

    lines = description.splitlines()
    start_index = None
    for index, line in enumerate(lines):
        if COLUMN_SECTION_RE.match(line.strip()):
            start_index = index + 1
            break

    if start_index is None:
        return []

    rows: list[list[str]] = []
    in_table = False
    for line in lines[start_index:]:
        stripped = line.strip()
        if in_table and HEADING_RE.match(stripped):
            break
        if "|" not in stripped:
            if in_table and stripped:
                break
            continue

        cells = _split_markdown_row(stripped)
        if len(cells) < 3:
            continue

        lower_cells = [cell.lower() for cell in cells[:3]]
        if lower_cells[0] == "column name" and lower_cells[1] in {"data type", "type"}:
            in_table = True
            continue
        if not in_table:
            continue
        if _is_separator(cells):
            continue

        rows.append(cells[:3])

    docs: list[ColumnDoc] = []
    current_section: str | None = None
    for cells in rows:
        if _is_section_row(cells):
            current_section = _clean_cell(cells[0])
            continue

        name = _clean_cell(cells[0])
        data_type = _clean_cell(cells[1])
        column_description = _clean_cell(cells[2])
        if not name or not data_type or not column_description:
            continue

        docs.append(
            ColumnDoc(
                name=name,
                data_type=data_type,
                description=column_description,
                section=current_section,
            )
        )

    return docs

