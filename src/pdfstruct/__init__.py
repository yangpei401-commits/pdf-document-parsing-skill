"""pdfstruct — structure-preserving parser for scholarly PDFs.

Public entry points::

    from pdfstruct.engine import open_pdf
    from pdfstruct.pipeline import parse_document

    doc = open_pdf("paper.pdf")
    result = parse_document(doc)

The package keeps a hard boundary between *observation* (glyph boxes, rules,
images) and *inference* (columns, sections, tables). Every inferred object keeps
the page number and bounding box it came from, so a reader can check it.
"""

__version__ = "1.0.1"

__all__ = ["__version__"]
