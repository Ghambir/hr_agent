from __future__ import annotations

import io


class ExtractionError(ValueError):
    """Raised when a resume file cannot be read."""


def extract_text(filename: str, data: bytes) -> str:
    """Extract plain text from an uploaded resume.

    Supports PDF, DOCX and plain text. PDF/DOCX parsers are imported lazily so
    the service starts even if those optional dependencies are absent.
    """
    lower = filename.lower()

    if lower.endswith(".txt"):
        return data.decode("utf-8", errors="replace").strip()

    if lower.endswith(".pdf"):
        try:
            import pdfplumber
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise ExtractionError("PDF support requires pdfplumber") from exc
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                pages = [page.extract_text() or "" for page in pdf.pages]
            return "\n".join(pages).strip()
        except Exception as exc:
            raise ExtractionError(f"Could not read PDF: {exc}") from exc

    if lower.endswith(".docx"):
        try:
            import docx
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise ExtractionError("DOCX support requires python-docx") from exc
        try:
            document = docx.Document(io.BytesIO(data))
            return "\n".join(p.text for p in document.paragraphs).strip()
        except Exception as exc:
            raise ExtractionError(f"Could not read DOCX: {exc}") from exc

    raise ExtractionError(f"Unsupported file type: {filename}")
