"""Document text extraction for supported SharePoint files."""

from __future__ import annotations

from io import BytesIO

from .models import ExtractedDocument, SharePointDocument
from .settings import SharePointDSRSettings


def extract_document_text(document: SharePointDocument, content: bytes, settings: SharePointDSRSettings) -> ExtractedDocument:
    try:
        if document.extension == "pdf":
            return _extract_pdf(content, settings.max_text_chars)
        if document.extension == "docx":
            return _extract_docx(content, settings.max_text_chars)
        if document.extension == "xlsx":
            return _extract_xlsx(content, settings.max_text_chars)
        if document.extension == "pptx":
            return _extract_pptx(content, settings.max_text_chars)
        return ExtractedDocument(text="", extraction_error=f"Unsupported extension: {document.extension}")
    except Exception as exc:
        return ExtractedDocument(text="", extraction_error=str(exc))


def _cap(text: str, limit: int) -> str:
    text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    return text[:limit]


def _extract_pdf(content: bytes, limit: int) -> ExtractedDocument:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(content))
    parts = []
    for page in reader.pages:
        parts.append(page.extract_text() or "")
        if sum(len(part) for part in parts) >= limit:
            break
    return ExtractedDocument(text=_cap("\n".join(parts), limit), pages_or_sheets=len(reader.pages))


def _extract_docx(content: bytes, limit: int) -> ExtractedDocument:
    from docx import Document

    document = Document(BytesIO(content))
    parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
    for table in document.tables[:20]:
        for row in table.rows[:50]:
            parts.append(" | ".join(cell.text for cell in row.cells if cell.text))
    return ExtractedDocument(text=_cap("\n".join(parts), limit), pages_or_sheets=0)


def _extract_xlsx(content: bytes, limit: int) -> ExtractedDocument:
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    parts = []
    for sheet in workbook.worksheets[:20]:
        parts.append(f"Sheet: {sheet.title}")
        for row in sheet.iter_rows(max_row=200, max_col=40, values_only=True):
            values = [str(value) for value in row if value is not None]
            if values:
                parts.append(" | ".join(values))
            if sum(len(part) for part in parts) >= limit:
                break
    return ExtractedDocument(text=_cap("\n".join(parts), limit), pages_or_sheets=len(workbook.worksheets))


def _extract_pptx(content: bytes, limit: int) -> ExtractedDocument:
    from pptx import Presentation

    presentation = Presentation(BytesIO(content))
    parts = []
    for index, slide in enumerate(presentation.slides, start=1):
        parts.append(f"Slide {index}")
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text:
                parts.append(shape.text)
        if sum(len(part) for part in parts) >= limit:
            break
    return ExtractedDocument(text=_cap("\n".join(parts), limit), pages_or_sheets=len(presentation.slides))

