"""Document loading with pluggable backends.

The built-in backend (:mod:`pdfstruct.pdfobj` + :mod:`pdfstruct.content`) is the
default because it has no third-party dependency and therefore runs anywhere.
PyMuPDF is used when importable, both as a faster path and to cross-check the
built-in extractor on files the built-in one struggles with.
"""

from __future__ import annotations

import os

from .content import Glyph, ImageBox, PageContent, Rule, extract_page
from .pdfobj import Name, PdfDocument, PdfError, Stream


class PageData:
    """Backend-neutral page: glyphs, vector rules, images, native text size."""

    def __init__(self, index, width, height, glyphs=None, rules=None, images=None,
                 rotation=0, backend="builtin"):
        self.index = index
        self.width = width
        self.height = height
        self.glyphs: list[Glyph] = glyphs or []
        self.rules: list[Rule] = rules or []
        self.images: list[ImageBox] = images or []
        self.rotation = rotation
        self.backend = backend

    @property
    def char_count(self) -> int:
        return sum(len(g.text) for g in self.glyphs)

    def text(self) -> str:
        """Raw glyph text in stream order (no layout correction)."""
        return "".join(g.text for g in sorted(self.glyphs, key=lambda g: g.seq))


class Document:
    def __init__(self, path, pages, meta, backend, warnings=None, encrypted=False,
                 truncated: bool = False):
        self.path = path
        self.pages: list[PageData] = pages
        self.meta = meta
        self.backend = backend
        self.warnings = warnings or []
        self.encrypted = encrypted
        self.truncated = truncated

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Document {os.path.basename(self.path)} pages={self.page_count} backend={self.backend}>"


def _looks_truncated(path: str) -> bool:
    """Does the file end with %%EOF?

    A download cut short leaves no trailer, and every object that never arrived is
    simply absent - whole pages can vanish without any error being raised.
    """
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 2048))
            return b"%%EOF" not in handle.read()
    except OSError:
        return False


def open_pdf(path: str, prefer: str = "auto") -> Document:
    """Open a PDF, choosing a backend.

    ``prefer`` may be ``auto``, ``builtin`` or ``pymupdf``. ``auto`` tries the
    built-in reader first and falls back to PyMuPDF if the file defeats it.
    """
    warnings: list[str] = []
    errors: list[str] = []
    if prefer in ("auto", "builtin"):
        try:
            return _open_builtin(path, warnings)
        except (PdfError, OSError, ValueError, IndexError) as exc:
            errors.append(f"builtin: {type(exc).__name__}: {exc}")
            if prefer == "builtin":
                raise
    if prefer in ("auto", "pymupdf"):
        try:
            return _open_pymupdf(path, warnings)
        except ImportError:
            errors.append("pymupdf: not installed")
        except Exception as exc:  # PyMuPDF raises its own error types
            errors.append(f"pymupdf: {type(exc).__name__}: {exc}")
    raise PdfError("could not read PDF with any backend: " + "; ".join(errors))


# --------------------------------------------------------------------------
# built-in backend
# --------------------------------------------------------------------------

def _open_builtin(path: str, warnings: list) -> Document:
    with open(path, "rb") as handle:
        data = handle.read()
    doc = PdfDocument(data)
    if doc.trailer.get("Encrypt"):
        warnings.append("document declares /Encrypt; extraction may be limited")
    pages = []
    for index, page in enumerate(doc.pages):
        content = extract_page(doc, index, page)
        data = PageData(
            index, content.width, content.height,
            content.glyphs, content.rules, content.images,
            content.rotation, "builtin",
        )
        data.skewed = content.skewed
        pages.append(data)
    meta = _read_info(doc)
    truncated = _looks_truncated(path)
    if truncated and not any("truncated" in w for w in warnings):
        warnings.append("file does not end with %%EOF: it appears truncated, so "
                        "objects that never arrived are missing from the parse")
    return Document(path, pages, meta, "builtin", warnings, truncated=truncated)


def _read_info(doc) -> dict:
    info = doc.resolve(doc.trailer.get("Info"))
    meta = {}
    if isinstance(info, dict):
        for key, field in (("Title", "title"), ("Author", "author"),
                           ("Subject", "subject"), ("CreationDate", "created")):
            value = doc.resolve(info.get(key))
            if isinstance(value, bytes):
                value = value.decode("latin-1", "replace")
            if isinstance(value, str) and value.strip():
                meta[field] = value.strip()
    return meta


# --------------------------------------------------------------------------
# PyMuPDF backend
# --------------------------------------------------------------------------

def _open_pymupdf(path: str, warnings: list) -> Document:
    import fitz  # type: ignore

    pdf = fitz.open(path)
    if pdf.is_encrypted and not pdf.authenticate(""):
        warnings.append("document is encrypted; opened without authentication")
    pages = []
    for index in range(pdf.page_count):
        page = pdf.load_page(index)
        rect = page.rect
        content = PageContent(index, rect.width, rect.height)
        for block in page.get_text("rawdict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    font = span.get("font", "")
                    size = float(span.get("size", 0) or 0)
                    flags = int(span.get("flags", 0) or 0)
                    color = "#%06x" % (int(span.get("color", 0)) & 0xFFFFFF)
                    for char in span.get("chars", []):
                        text = char.get("c", "")
                        if not text:
                            continue
                        x0, y0, x1, y1 = char["bbox"]
                        content.glyphs.append(Glyph(
                            text, (x0, y0, x1, y1), size, font,
                            bool(flags & 16), bool(flags & 2), False, False,
                            content.next_seq(), y1, color,
                        ))
        for drawing in page.get_drawings():
            for item in drawing.get("items", []):
                if item[0] == "re":
                    r = item[1]
                    content.rules.append(Rule(r.x0, r.y0, r.x1, r.y1))
                elif item[0] == "l":
                    p, q = item[1], item[2]
                    content.rules.append(Rule(p.x, p.y, q.x, q.y))
        for image in page.get_images(full=True):
            try:
                for r in page.get_image_rects(image[0]):
                    content.images.append(ImageBox((r.x0, r.y0, r.x1, r.y1)))
            except Exception:
                continue
        pages.append(PageData(index, rect.width, rect.height, content.glyphs,
                              content.rules, content.images, 0, "pymupdf"))
    meta = {}
    info = pdf.metadata or {}
    for key in ("title", "author", "subject", "creationDate"):
        value = info.get(key)
        if isinstance(value, str) and value.strip():
            meta[{"creationDate": "created"}.get(key, key)] = value.strip()
    pdf.close()
    truncated = _looks_truncated(path)
    if truncated:
        warnings.append("file does not end with %%EOF: it appears truncated")
    return Document(path, pages, meta, "pymupdf", warnings, truncated=truncated)
