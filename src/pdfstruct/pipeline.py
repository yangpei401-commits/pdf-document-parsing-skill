"""End-to-end document parsing: pages -> ordered, anchored structure.

Everything a consumer needs is attached to an anchor: ``page`` (1-based in the
output), ``bbox`` in PDF points with a top-left origin, and for text the exact
characters. Blocks that could not be parsed are reported with a reason rather
than dropped, because a silently missing table is worse than a flagged one.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter

from .formulas import detect_formulas
from .layout import (LayoutBox, Line, build_lines, column_boxes, detect_margins,
                     is_margin_line, paragraphize, xy_cut)
from .sections import detect_sections, outline
from .tables import detect_tables, merge_cross_page

FIGURE_CAPTION = re.compile(
    r"^\s*(?:Figure|FIGURE|Fig\.)\s*([0-9]+[A-Za-z]?|[IVX]+)\s*[.:|\u2014\u2013-]?\s*(.*)$"
)
# "[1]", "1.", and the full-width forms Chinese typesetting uses: "［1］", "１．".
REFERENCE_ENTRY = re.compile(
    r"^\s*(?:[\[［](\d{1,3})[\]］]|(\d{1,3})\s*[.)．、]|[（(](\d{1,3})[)）])\s*")
FOOTNOTE_MARK = re.compile(r"^\s*(?:[\u2020\u2021*]|\d{1,2})\s+")


class _Page:
    def __init__(self, data):
        self.data = data
        self.index = data.index
        self.width = data.width
        self.height = data.height
        self.lines = []
        self.header_lines = []
        self.footer_lines = []
        self.tables = []
        self.figures = []
        self.footnotes = []
        self.boxes = []
        self.blocks = []
        self.columns = []


def parse_document(doc, include_text: bool = True, max_pages: int | None = None) -> dict:
    pages_data = doc.pages if max_pages is None else doc.pages[:max_pages]
    pages = [_Page(data) for data in pages_data]
    for page in pages:
        page.source_path = doc.path
    for page in pages:
        page.lines = build_lines(data_glyphs(page), page.index + 1)

    headers, footers, margin_info = detect_margins(
        [p.lines for p in pages], [p.height for p in pages]
    )

    body_size = _body_size(pages, headers, footers)
    diagnostics: list[dict] = []
    if getattr(doc, "truncated", False):
        diagnostics.append({
            "code": "truncated_file",
            "message": ("the PDF does not end with %%EOF; unreceived objects are "
                        "missing, so whole pages or their content may be absent"),
        })
    for page in pages:
        _split_margins(page, headers, footers)
        body_lines = [l for l in page.lines if l not in page.header_lines
                      and l not in page.footer_lines]
        _analyse_page(page, body_lines, body_size, diagnostics)

    tables = merge_cross_page([t for page in pages for t in page.tables])
    _reattach_tables(pages, tables)

    paragraphs = _collect_paragraphs(pages)
    if pages:
        paragraphs = _mark_front_matter(paragraphs, pages[0].height, body_size)
    paragraphs, section_info = detect_sections(paragraphs)
    paragraphs = _link_sections(paragraphs)
    references = _collect_references(paragraphs)
    abstract = _collect_abstract(paragraphs)
    figures = [figure for page in pages for figure in page.figures]
    formulas = [formula for page in pages for formula in page.formulas]

    full_text = _full_text(pages)
    native, excluded_chars = _native_text(pages)
    quality = _quality(pages, native, full_text, paragraphs, tables)
    quality["excluded_margin_chars"] = excluded_chars
    footnotes = [
        {
            "page": page.index + 1,
            "bbox": [round(line.x0, 1), round(line.y0, 1), round(line.x1, 1), round(line.y1, 1)],
            "text": line.text,
        }
        for page in pages for line in page.footnotes
    ]
    language = _detect_language(pages)
    title = next((p["text"] for p in paragraphs if p.get("role") == "title"), None)
    authors = next((p["text"] for p in paragraphs if p.get("role") == "authors"), None)

    document = {
        "file": doc.path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1],
        "pages": len(pages),
        "backend": doc.backend,
        "metadata": doc.meta,
        "title": title,
        "authors": authors,
        "language": language,
        "body_font_size_pt": round(body_size, 2),
        "warnings": list(doc.warnings),
    }
    result = {
        "document": document,
        "layout": {
            "margins": margin_info,
            "pages": [
                {
                    "page": page.index + 1,
                    "width_pt": round(page.width, 1),
                    "height_pt": round(page.height, 1),
                    "columns": len(page.columns),
                    "column_boxes": [[round(a, 1), round(b, 1)] for a, b in page.columns],
                    "blocks_in_reading_order": [b["id"] for b in page.blocks],
                }
                for page in pages
            ],
        },
        "outline": outline(paragraphs),
        "section_info": section_info,
        "blocks": _flatten_blocks(pages),
        "tables": tables,
        "figures": figures,
        "formulas": formulas,
        "references": references,
        "abstract": abstract,
        "footnotes": footnotes,
        "quality": quality,
        "diagnostics": diagnostics,
    }
    if include_text:
        result["text"] = full_text
    return result


# --------------------------------------------------------------------------
# page helpers
# --------------------------------------------------------------------------

def data_glyphs(page: _Page):
    return [g for g in page.data.glyphs if not g.hidden]


_EQUATION_TAG = re.compile(r"^\(\d{1,3}[a-z]?\)$")


def _attach_equation_tags(lines):
    """Re-join a display equation's right-margin number to the equation.

    The tag is set flush right, far enough from the formula that the line
    splitter treats it as its own line. Left separate, the number lands in a
    block of its own and the formula loses it.
    """
    if not lines:
        return lines
    tags = [i for i, line in enumerate(lines) if _EQUATION_TAG.match(line.text.strip())]
    if not tags:
        return lines
    consumed = set()
    result = list(lines)
    for index in tags:
        tag = result[index]
        best = None
        for offset, candidate in enumerate(result):
            if offset == index or offset in consumed:
                continue
            if abs(candidate.baseline_y() - tag.baseline_y()) > 0.5 * max(candidate.size, tag.size):
                continue
            gap = tag.x0 - candidate.x1
            if gap < 0 or gap > 260:
                continue
            if best is None or candidate.x1 > result[best].x1:
                best = offset
        if best is None:
            continue
        combined = Line(result[best].glyphs + tag.glyphs, result[best].page)
        combined.text = result[best].text + " " + tag.text.strip()
        result[best] = combined
        consumed.add(index)
    return [line for index, line in enumerate(result) if index not in consumed]


def _detect_language(pages) -> str | None:
    """Coarse script detection: zh, ja, en, or None when there is no text.

    It drives two decisions downstream: whether to join lines without a space,
    and what to report for a contract that asks for ``language``.
    """
    from .layout import is_cjk
    cjk = kana = latin = 0
    for page in pages:
        for glyph in page.data.glyphs:
            text = glyph.text
            if not text:
                continue
            code = ord(text[0])
            if 0x3040 <= code <= 0x30FF:      # hiragana / katakana
                kana += 1
            elif is_cjk(text[0]):
                cjk += 1
            elif text[0].isalpha():
                latin += 1
    total = cjk + kana + latin
    if total == 0:
        return None
    if (cjk + kana) / total < 0.05:
        return "en"
    return "ja" if kana > 0.02 * total else "zh"


def _body_size(pages, headers, footers) -> float:
    weights: Counter = Counter()
    for page in pages:
        for line in page.lines:
            if is_margin_line(line, page.height, headers, footers):
                continue
            weights[round(line.size, 1)] += len(line.text)
    if not weights:
        return 10.0
    return weights.most_common(1)[0][0]


def _split_margins(page: _Page, headers, footers) -> None:
    for line in page.lines:
        location = is_margin_line(line, page.height, headers, footers)
        if location == "header":
            page.header_lines.append(line)
        elif location == "footer":
            page.footer_lines.append(line)


def _analyse_page(page: _Page, body_lines, body_size, diagnostics) -> None:
    page.data._lines_for_tables = body_lines
    page.data._number = page.index + 1
    tables = detect_tables(page.data)
    page.tables = tables
    body_lines = _attach_equation_tags(body_lines)
    rotated_cjk = sum(1 for glyph in page.data.glyphs
                      if glyph.rotated and _is_cjk_char(glyph.text))
    if rotated_cjk >= 20 and page.data.char_count:
        diagnostics.append({
            "page": page.index + 1,
            "code": "vertical_text",
            "message": (f"{rotated_cjk} rotated CJK glyphs: vertical writing is not "
                        "re-ordered, so reading order on this page is unreliable"),
        })
    if getattr(page.data, "skewed", False):
        diagnostics.append({
            "page": page.index + 1,
            "code": "skewed_text",
            "message": ("text baselines are rotated/skewed on this page; "
                        "bounding boxes are approximate"),
        })
    page.figures = _detect_figures(page, body_lines)
    page.footnotes = _detect_footnotes(page, body_lines, body_size)
    page.formulas = []

    occupied = [t["bbox"] for t in tables] + [f["bbox"] for f in page.figures]
    text_lines = [
        line for line in body_lines
        if not _inside_any(line, occupied) and line not in page.footnotes
    ]

    boxes = [LayoutBox("line", line, line.x0, line.y0, line.x1, line.y1)
             for line in text_lines]
    for table in tables:
        x0, y0, x1, y1 = table["bbox"]
        boxes.append(LayoutBox("table", table, x0, y0, x1, y1))
    for figure in page.figures:
        x0, y0, x1, y1 = figure["bbox"]
        boxes.append(LayoutBox("figure", figure, x0, y0, x1, y1))

    # Full-width elements (titles, wide headings, spanning figures) must break
    # the paragraph flow, or the buffer's left/right edges become meaningless.
    # They are also excluded from column detection, which would otherwise see a
    # full-width heading as a barrier and report a single column per page.
    if boxes:
        text_width = max(box.x1 for box in boxes) - min(box.x0 for box in boxes)
        page.full_width = 0.62 * text_width
        narrow = [box for box in boxes if (box.x1 - box.x0) <= page.full_width]
    else:
        page.full_width = 0.0
        narrow = []
    page.columns = column_boxes(narrow if len(narrow) >= 4 else boxes)
    ordered = xy_cut(boxes)
    page.boxes = ordered
    page.blocks = _blocks_from_boxes(page, ordered, body_size)

    # Pages with images and (almost) no text are scans: no amount of layout
    # analysis will help, so try OCR on the embedded image before giving up.
    if page.data.char_count < 40 and page.data.images:
        _apply_ocr(page, body_size, diagnostics)

    if page.data.char_count == 0 and not page.data.images:
        # The built-in reader found nothing. Before reporting the page as empty,
        # ask any text tool the environment provides.
        from . import external
        recovered, engine = external.page_texts(page.source_path, [page.index + 1])
        text = (recovered or {}).get(page.index + 1, "").strip()
        if text:
            page.blocks.append({
                "id": f"p{page.index + 1}ext1",
                "type": "paragraph",
                "page": page.index + 1,
                "bbox": [0.0, 0.0, round(page.width, 1), round(page.height, 1)],
                "text": re.sub(r"\s+", " ", text)[:4000],
                "font_size": round(body_size, 2),
                "bold": False, "italic": False, "column": 0, "line_count": 1,
                "indent_pt": 0.0, "dehyphenated": 0, "lines": [],
                "confidence": 0.4, "encoding_suspect": False,
                "source": "external-tool", "bbox_source": "page",
                "external_tool": engine, "_spaces_inserted": 0,
            })
            diagnostics.append({
                "page": page.index + 1,
                "code": "external_text_used",
                "message": f"the built-in reader found no text; {engine} supplied it "
                           f"(the anchor is the page, not a measured box)",
            })
        else:
            diagnostics.append({
                "page": page.index + 1,
                "code": "empty_page",
                "message": ("no glyphs and no images were found on this page, and no "
                            "external text tool could read it either"),
            })

    _collect_page_formulas(page, text_lines, body_size, diagnostics)


def _apply_ocr(page: _Page, body_size: float, diagnostics: list) -> None:
    """Recover text from a page image, or say precisely why we cannot."""
    from . import ocr as ocr_module

    page_number = page.index + 1
    result = ocr_module.ocr_page(page.data)
    if result is None or not result.text.strip():
        engines = ocr_module.available_engines()
        diagnostics.append({
            "page": page_number,
            "code": "ocr_unavailable",
            "message": ("no text layer on this page and no usable OCR engine; "
                        f"engines found: {', '.join(engines) if engines else 'none'}"),
        })
        return
    blocks = []
    page_box = result.page_box or (0.0, 0.0, 612.0, 792.0)
    band_height = (page_box[3] - page_box[1]) / max(1, len(result.lines))
    for index, line in enumerate(result.lines):
        text = re.sub(r"\s+", " ", line.text).strip()
        if not text:
            continue
        if line.bbox is None:
            # The engine gave text but no geometry. Spread the lines over the
            # image in reading order and label the anchor as synthetic, so a
            # reader never mistakes it for a measured box.
            top = page_box[1] + index * band_height
            bbox = [round(page_box[0], 1), round(top, 1),
                    round(page_box[2], 1), round(top + band_height, 1)]
            bbox_source = "synthetic"
        else:
            bbox = [round(v, 1) for v in line.bbox]
            bbox_source = "engine"
        blocks.append({
            "id": f"p{page_number}ocr{index + 1}",
            "type": "paragraph",
            "page": page_number,
            "bbox": bbox,
            "text": text,
            "font_size": round(body_size, 2),
            "bold": False,
            "italic": False,
            "column": 0,
            "line_count": 1,
            "indent_pt": 0.0,
            "dehyphenated": 0,
            "lines": [{"page": page_number, "bbox": bbox, "text": text}],
            "confidence": round(min(0.85, 0.35 + 0.5 * line.confidence)
                                * (0.5 if bbox_source == "synthetic" else 1.0), 3),
            "encoding_suspect": False,
            "source": "ocr",
            "bbox_source": bbox_source,
            "ocr_engine": result.engine,
            "_spaces_inserted": 0,
        })
    page.blocks.extend(blocks)
    page.ocr_engine = result.engine
    if result.downscaled:
        diagnostics.append({
            "page": page_number,
            "code": "ocr_downscaled",
            "message": ("page image exceeded the pixel budget and was downscaled "
                        "before OCR; accuracy may be reduced"),
        })
    diagnostics.append({
        "page": page_number,
        "code": "ocr_used",
        "message": (f"page had no text layer; {len(blocks)} line(s) recovered with "
                    f"{result.engine} at mean confidence "
                    f"{result.mean_confidence:.2f}"),
    })


def _is_cjk_char(text: str) -> bool:
    from .layout import is_cjk
    return bool(text) and is_cjk(text[0])


def _inside_any(line, boxes) -> bool:
    cx = (line.x0 + line.x1) / 2.0
    cy = (line.y0 + line.y1) / 2.0
    for x0, y0, x1, y1 in boxes:
        if x0 - 2 <= cx <= x1 + 2 and y0 - 2 <= cy <= y1 + 2:
            return True
    return False


def _detect_figures(page: _Page, body_lines) -> list[dict]:
    images = [img for img in page.data.images if img.x1 - img.x0 > 20 and img.y1 - img.y0 > 20]
    clusters: list[list] = []
    for image in images:
        placed = False
        for cluster in clusters:
            if any(_near(image, other, 24) for other in cluster):
                cluster.append(image)
                placed = True
                break
        if not placed:
            clusters.append([image])
    figures = []
    for cluster in clusters:
        x0 = min(i.x0 for i in cluster)
        y0 = min(i.y0 for i in cluster)
        x1 = max(i.x1 for i in cluster)
        y1 = max(i.y1 for i in cluster)
        caption = None
        for line in body_lines:
            if y1 - 4 <= line.y0 <= y1 + 70:
                match = FIGURE_CAPTION.match(line.text)
                if match:
                    caption = {
                        "number": match.group(1),
                        "text": match.group(2).strip(),
                        "bbox": [round(line.x0, 1), round(line.y0, 1),
                                 round(line.x1, 1), round(line.y1, 1)],
                    }
                    y1 = max(y1, line.y1)
                    break
        figures.append({
            "page": page.index + 1,
            "bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
            "width_pt": round(x1 - x0, 1),
            "height_pt": round(y1 - y0, 1),
            "caption": caption,
            "confidence": 0.9 if caption else 0.6,
        })
    return figures


def _near(a, b, tolerance: float) -> bool:
    return not (a.x1 + tolerance < b.x0 or b.x1 + tolerance < a.x0
                or a.y1 + tolerance < b.y0 or b.y1 + tolerance < a.y0)


def _detect_footnotes(page: _Page, body_lines, body_size) -> list:
    """Small-type lines below a short rule near the bottom of the page."""
    candidates = [
        line for line in body_lines
        if line.size < body_size * 0.92 and line.y0 > page.height * 0.72
    ]
    if not candidates:
        return []
    top = min(line.y0 for line in candidates)
    rule = None
    for candidate in page.data.rules:
        if candidate.horizontal and candidate.width < page.width * 0.45:
            if abs(candidate.y1 - top) < 22 and candidate.x0 < page.width * 0.45:
                rule = candidate
                break
    if rule is None and top < page.height * 0.80:
        return []
    return candidates


def _blocks_from_boxes(page: _Page, boxes, body_size) -> list[dict]:
    blocks: list[dict] = []
    counter = 0
    buffer: list = []

    def flush():
        nonlocal counter, buffer
        if not buffer:
            return
        for paragraph in paragraphize(buffer):
            counter += 1
            blocks.append(_paragraph_block(page, paragraph, f"p{page.index + 1}b{counter}"))
        buffer = []

    for box in boxes:
        if box.kind == "line":
            # The paragraph buffer must not span columns: paragraphize derives
            # its left/right edges from the buffer, and mixing columns makes
            # every line look short or indented.
            if buffer and not _same_flow(buffer[-1], box.line, page.columns,
                                         page.full_width):
                flush()
            buffer.append(box.line)
            continue
        flush()
        counter += 1
        if box.kind == "table":
            blocks.append({
                "id": f"p{page.index + 1}b{counter}",
                "type": "table",
                "page": page.index + 1,
                "bbox": box.payload["bbox"],
                "column": _box_column(box, page.columns),
                "table_index": page.tables.index(box.payload),
                "confidence": box.payload["confidence"],
            })
        elif box.kind == "figure":
            blocks.append({
                "id": f"p{page.index + 1}b{counter}",
                "type": "figure",
                "page": page.index + 1,
                "bbox": box.payload["bbox"],
                "column": _box_column(box, page.columns),
                "figure_index": page.figures.index(box.payload),
                "confidence": box.payload["confidence"],
            })
    flush()
    return blocks


def _paragraph_block(page: _Page, paragraph: dict, block_id: str) -> dict:
    text = paragraph["text"]
    column = _column_index(paragraph, page.columns)
    letters = sum(1 for ch in text if ch.isalpha())
    suspect = len(text) > 12 and letters < 0.35 * len(text) and " " not in text
    return {
        "id": block_id,
        "type": "paragraph",
        "page": page.index + 1,
        "bbox": [round(paragraph["x0"], 1), round(paragraph["y0"], 1),
                 round(paragraph["x1"], 1), round(paragraph["y1"], 1)],
        "text": text,
        "font_size": round(paragraph["size"], 2),
        "bold": paragraph["bold"],
        "italic": paragraph["italic"],
        "column": column,
        "line_count": paragraph["line_count"],
        "indent_pt": round(paragraph["first_line_indent"] - paragraph["left"], 1),
        "dehyphenated": paragraph["dehyphenated"],
        "lines": [
            {"page": page.index + 1,
             "bbox": [round(l.x0, 1), round(l.y0, 1), round(l.x1, 1), round(l.y1, 1)],
             "text": l.text}
            for l in paragraph["lines"]
        ],
        "encoding_suspect": suspect,
        "confidence": 0.4 if suspect else (0.98 if paragraph["spaces_inserted"] == 0 else 0.95),
        "_spaces_inserted": paragraph["spaces_inserted"],
    }


def _same_flow(previous, line, columns, full_width: float = 0.0) -> bool:
    """Keep accumulating lines only while reading order stays coherent."""
    if full_width:
        if (previous.x1 - previous.x0) > full_width or (line.x1 - line.x0) > full_width:
            return False
    prev_column = _line_column(previous, columns)
    column = _line_column(line, columns)
    if prev_column != column:
        return False
    if line.y0 < previous.y0 - 2.0:  # moved back up the page
        return False
    gap = line.y0 - previous.y1
    if gap > max(4.0 * max(previous.size, line.size), 40.0):
        return False
    return True


def _line_column(line, columns) -> int:
    centre = (line.x0 + line.x1) / 2.0
    for index, (left, right) in enumerate(columns or []):
        if left - 4 <= centre <= right + 4:
            return index
    return 0


def _box_column(box, columns) -> int:
    centre = (box.x0 + box.x1) / 2.0
    for index, (left, right) in enumerate(columns or []):
        if left - 4 <= centre <= right + 4:
            return index
    return 0


def _column_index(paragraph: dict, columns) -> int:
    centre = (paragraph["x0"] + paragraph["x1"]) / 2.0
    for index, (left, right) in enumerate(columns):
        if left - 4 <= centre <= right + 4:
            return index
    return 0


def _collect_page_formulas(page: _Page, text_lines, body_size, diagnostics) -> None:
    columns = page.columns or [(0.0, page.width)]
    formulas = detect_formulas(text_lines, columns, body_size)
    for formula in formulas:
        formula["block_type"] = "formula"
    page.formulas = formulas
    if formulas:
        for block in page.blocks:
            if block["type"] != "paragraph":
                continue
            for formula in formulas:
                if _overlaps(block["bbox"], formula["bbox"]):
                    block["type"] = "formula"
                    if formula.get("text"):
                        block["text"] = formula["text"]
                    block["formula_number"] = formula["number"]
                    block["formula_latex_guess"] = formula["latex_guess"]
                    break


def _overlaps(a, b) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _reattach_tables(pages, tables) -> None:
    by_page: dict[int, list] = {}
    for table in tables:
        by_page.setdefault(table["page"], []).append(table)
        for continuation in table.get("continuation_tables") or []:
            by_page.setdefault(continuation["page"], []).append(continuation)
    for page in pages:
        page.tables = by_page.get(page.index + 1, [])
        for block in page.blocks:
            if block["type"] == "table":
                index = block.get("table_index", 0)
                found = None
                for candidate_index, table in enumerate(page.tables):
                    if _same_bbox(block["bbox"], table["bbox"]):
                        found = candidate_index
                        break
                block["table_index"] = found if found is not None else 0


def _same_bbox(a, b) -> bool:
    return all(abs(x - y) < 2.0 for x, y in zip(a, b))


def _flatten_blocks(pages) -> list[dict]:
    return [block for page in pages for block in page.blocks]


# --------------------------------------------------------------------------
# document-level assembly
# --------------------------------------------------------------------------

def _collect_paragraphs(pages) -> list[dict]:
    paragraphs = []
    for page in pages:
        for block in page.blocks:
            if block["type"] not in ("paragraph", "formula"):
                continue
            paragraphs.append({
                "text": block["text"],
                "page": block["page"],
                "bbox": block["bbox"],
                "size": block["font_size"],
                "bold": block["bold"],
                "italic": block["italic"],
                "lines": block["lines"],
                "column": block.get("column", 0),
                "indent_pt": block.get("indent_pt", 0.0),
                "spaces_inserted": block.get("_spaces_inserted", 0),
                "block_ids": [block["id"]],
                "pages": [block["page"]],
            })
    # Merge a paragraph that continues across a page break.
    merged: list[dict] = []
    for paragraph in paragraphs:
        previous = merged[-1] if merged else None
        if previous is not None and _continues(previous, paragraph):
            joiner = "" if previous["text"].endswith("-") else " "
            previous["text"] = previous["text"] + joiner + paragraph["text"]
            previous["lines"].extend(paragraph["lines"])
            previous["block_ids"].extend(paragraph["block_ids"])
            previous["pages"].append(paragraph["page"])
            previous["continued_across_pages"] = True
            previous["bbox"] = [min(previous["bbox"][0], paragraph["bbox"][0]),
                                min(previous["bbox"][1], paragraph["bbox"][1]),
                                max(previous["bbox"][2], paragraph["bbox"][2]),
                                max(previous["bbox"][3], paragraph["bbox"][3])]
            continue
        merged.append(paragraph)
    return merged


def _continues(previous: dict, paragraph: dict) -> bool:
    if paragraph["page"] != previous["pages"][-1] + 1:
        return False
    if paragraph.get("column") != previous.get("column"):
        return False
    previous_text = previous["text"].rstrip()
    if not previous_text or previous_text.endswith((".", "!", "?", ":")):
        return False
    if abs(previous["size"] - paragraph["size"]) > 0.7:
        return False
    return True


def _mark_front_matter(paragraphs: list[dict], first_page_height: float,
                       body_size: float) -> list[dict]:
    """Label the title and author block so they cannot become headings.

    Title lines are the large-type paragraphs at the top of page 1; they are
    merged into one block because a long title wraps across lines that the
    paragraph splitter cannot know belong together.
    """
    if not paragraphs:
        return paragraphs
    title_indices: list[int] = []
    for index, paragraph in enumerate(paragraphs):
        if paragraph["page"] != 1:
            break
        if paragraph["bbox"][3] > 0.45 * first_page_height:
            break
        text = paragraph["text"].strip()
        # A numbered line is a section heading, never a title.
        if re.match(r"^\d{1,2}(\.\d{1,2})*\.?\s+\S", text):
            break
        if text.lower().rstrip(":") in ("abstract", "introduction", "keywords"):
            break
        if text.strip() in ("摘要", "引言", "绪论", "关键词", "参考文献"):
            break
        if paragraph["size"] >= body_size * 1.18:
            title_indices.append(index)
        else:
            break
    if title_indices:
        first = paragraphs[title_indices[0]]
        pieces = [paragraphs[i]["text"].strip() for i in title_indices]
        joined = pieces[0]
        for piece in pieces[1:]:
            joined = joined + ("" if joined.endswith("-") else " ") + piece
        first["text"] = re.sub(r"\s+", " ", joined).strip()
        first["role"] = "title"
        for index in title_indices[1:]:
            bbox = paragraphs[index]["bbox"]
            first["bbox"] = [min(first["bbox"][0], bbox[0]), min(first["bbox"][1], bbox[1]),
                             max(first["bbox"][2], bbox[2]), max(first["bbox"][3], bbox[3])]
        for index in reversed(title_indices[1:]):
            del paragraphs[index]

    author_indices: list[int] = []
    for index, paragraph in enumerate(paragraphs):
        if paragraph["page"] != 1:
            break
        if paragraph.get("role") == "title":
            continue
        if paragraph["bbox"][3] > 0.52 * first_page_height:
            break
        text = paragraph["text"].strip()
        lower = text.lower()
        if lower.startswith(("abstract", "1.", "i.")) or len(text) > 700:
            break
        # Stop at the first thing that looks like a section heading: author
        # blocks are short, name-dense and never numbered.
        if re.match(r"^\d{1,2}(\.\d{1,2})*\.?\s+\S", text):
            break
        if paragraph["bold"] and len(text.split()) <= 6:
            break
        if paragraph["size"] > body_size * 1.15:
            break
        looks_like_names = (
            "@" in text
            or len(re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z]+", text)) >= 2
            or re.search(r"(University|Institute|Laborator|Corporation|Department|School|Inc\.)", text)
        )
        if not looks_like_names and author_indices:
            break
        if not looks_like_names:
            break
        author_indices.append(index)
    if author_indices:
        first = paragraphs[author_indices[0]]
        joined = " ".join(paragraphs[i]["text"].strip() for i in author_indices)
        first["text"] = re.sub(r"\s+", " ", joined).strip()
        first["role"] = "authors"
        for index in author_indices[1:]:
            bbox = paragraphs[index]["bbox"]
            first["bbox"] = [min(first["bbox"][0], bbox[0]), min(first["bbox"][1], bbox[1]),
                             max(first["bbox"][2], bbox[2]), max(first["bbox"][3], bbox[3])]
        for index in reversed(author_indices[1:]):
            del paragraphs[index]
    return paragraphs


def _link_sections(paragraphs: list[dict]) -> list[dict]:
    current_path = ""
    for paragraph in paragraphs:
        if paragraph.get("role") == "heading":
            current_path = paragraph.get("section_path") or ""
        else:
            paragraph["section_path"] = current_path
    return paragraphs


def _collect_references(paragraphs: list[dict]) -> list[dict]:
    references = []
    in_references = False
    current = None
    for paragraph in paragraphs:
        role = paragraph.get("role")
        if role == "heading":
            lower = paragraph["text"].strip().lower().rstrip(":")
            in_references = lower in ("references", "bibliography", "literature cited",
                                      "参考文献", "引用文献")
            current = None
            continue
        text = paragraph["text"]
        if in_references:
            match = REFERENCE_ENTRY.match(text)
            if match or current is None:
                if current is not None:
                    references.append(current)
                label = ((match.group(1) or match.group(2) or match.group(3))
                         if match else str(len(references) + 1))
                current = {
                    "label": label,
                    "text": text,
                    "page": paragraph["page"],
                    "bbox": paragraph["bbox"],
                }
            else:
                current["text"] = current["text"] + " " + text
        elif paragraph.get("in_back_matter") and REFERENCE_ENTRY.match(text):
            match = REFERENCE_ENTRY.match(text)
            references.append({
                "label": match.group(1) or match.group(2) or match.group(3),
                "text": text,
                "page": paragraph["page"],
                "bbox": paragraph["bbox"],
            })
    if current is not None:
        references.append(current)
    return references


def _collect_abstract(paragraphs: list[dict]) -> dict | None:
    collecting = False
    parts = []
    pages = []
    bbox = None
    for paragraph in paragraphs:
        role = paragraph.get("role")
        if role == "heading":
            lower = paragraph["text"].strip().lower().rstrip(":")
            if lower in ("abstract", "摘要", "概要", "内容摘要"):
                collecting = True
                continue
            if collecting:
                break
        if collecting:
            parts.append(paragraph["text"])
            pages.append(paragraph["page"])
            if bbox is None:
                bbox = list(paragraph["bbox"])
            else:
                bbox = [min(bbox[0], paragraph["bbox"][0]), min(bbox[1], paragraph["bbox"][1]),
                        max(bbox[2], paragraph["bbox"][2]), max(bbox[3], paragraph["bbox"][3])]
    if not parts:
        return None
    return {
        "text": " ".join(parts),
        "pages": sorted(set(pages)),
        "bbox": bbox,
    }


def _full_text(pages) -> str:
    """Document text in reading order, including tables, formulas and captions.

    Paragraph text alone would silently drop tabular data and display formulas,
    which are exactly the parts a reader cannot reconstruct from prose.
    """
    parts: list[str] = []
    for page in pages:
        for block in page.blocks:
            kind = block["type"]
            if kind in ("paragraph", "formula") and block.get("text"):
                parts.append(block["text"])
            elif kind == "table":
                table = _table_for_block(page, block)
                if table is None:
                    continue
                # A cross-page table keeps one grid in `structure`, but its text
                # is emitted page by page: page 1's rows at page 1, the
                # continuation's rows at page 2, where its caption also lives.
                row_pages = table.get("row_pages") or []
                block_page = block.get("page")
                skip = table.get("header_rows", 0) if table.get("merged_into") else 0
                for index, row in enumerate(table["rows"]):
                    if index < skip:
                        continue
                    page_of_row = row_pages[index] if index < len(row_pages) else table["page"]
                    if row_pages and block_page is not None and page_of_row != block_page:
                        continue
                    cells = [cell.get("text", "") for cell in row if not cell.get("covered")]
                    line = "\t".join(value for value in cells if value)
                    if line:
                        parts.append(line)
            elif kind == "figure":
                figure = _figure_for_block(page, block)
                caption = (figure or {}).get("caption") or {}
                if caption.get("text"):
                    parts.append(caption["text"])
    return "\n\n".join(parts)


def _table_for_block(page, block):
    index = block.get("table_index")
    if isinstance(index, int) and 0 <= index < len(page.tables):
        return page.tables[index]
    for table in page.tables:
        if _same_bbox(block["bbox"], table["bbox"]):
            return table
    return None


def _figure_for_block(page, block):
    index = block.get("figure_index")
    if isinstance(index, int) and 0 <= index < len(page.figures):
        return page.figures[index]
    for figure in page.figures:
        if _same_bbox(block["bbox"], figure["bbox"]):
            return figure
    return None


def _emitted_text(paragraphs, tables, figures, formulas) -> str:
    parts = [p["text"] for p in paragraphs]
    for table in tables:
        for row in table["rows"]:
            parts.extend(cell.get("text", "") for cell in row)
    for figure in figures:
        if figure.get("caption"):
            parts.append(figure["caption"].get("text", ""))
    return "\n".join(parts)


def _native_text(pages) -> tuple[str, int]:
    """Glyph characters that belong to the body stream.

    Running headers, footers and footnotes are excluded on purpose — they are
    reported separately — so counting them here would make the parser look like
    it dropped text it deliberately kept out of the flow.
    """
    parts: list[str] = []
    excluded = 0
    for page in pages:
        skip = set()
        for line in list(page.header_lines) + list(page.footer_lines) + list(page.footnotes):
            for glyph in line.glyphs:
                skip.add(glyph.seq)
        for glyph in sorted(page.data.glyphs, key=lambda g: g.seq):
            if glyph.seq in skip:
                if not glyph.text.isspace():
                    excluded += len(glyph.text)
                continue
            parts.append(glyph.text)
    return "".join(parts), excluded


def _quality(pages, native: str, emitted: str, paragraphs, tables) -> dict:
    native_counter = Counter(ch for ch in native if not ch.isspace())
    emitted_counter = Counter(ch for ch in emitted if not ch.isspace())
    overlap = sum((native_counter & emitted_counter).values())
    # A page with no text layer has nothing to audit against; reporting 0.0
    # would read as "the parser lost everything", which is the opposite of what
    # happened, so the metric is null and the basis says why.
    native_total = sum(native_counter.values())
    recall = round(overlap / native_total, 4) if native_total else None
    whitespace_native = sum(1 for ch in native if ch.isspace())
    spaces_emitted = sum(1 for ch in emitted if ch.isspace())
    order_violations = 0
    previous = None
    for paragraph in paragraphs:
        if previous is not None and paragraph["page"] == previous["page"]:
            if paragraph.get("column") == previous.get("column") and \
                    paragraph["bbox"][1] + 2 < previous["bbox"][1]:
                order_violations += 1
        previous = paragraph
    return {
        "char_recall": recall,
        "char_recall_basis": "glyph audit" if native_total else "no text layer; nothing to audit against",
        "native_chars": sum(native_counter.values()),
        "emitted_chars": sum(emitted_counter.values()),
        "native_whitespace": whitespace_native,
        "emitted_whitespace": spaces_emitted,
        "order_violations": order_violations,
        "paragraphs": len(paragraphs),
        "tables": len(tables),
        "pages": len(pages),
        "spaces_synthesised": sum(p.get("spaces_inserted", 0) for p in paragraphs),
    }
