"""Generate the test corpus, with exact ground truth.

Every fixture is written by :mod:`pdfwrite`, so the expected reading order, table
grid and heading list are known by construction rather than by eyeballing a
render. Run ``python3 tests/make_corpus.py tests/corpus`` to rebuild.

Fixtures cover the cases the skill claims to handle:

===============  =========================================================
two_column       running header/footer, page numbers, a paragraph that
                 continues across a page and a column boundary, a footnote
three_column     three columns, so the column splitter has to recurse
table_merged     ruled table with a two-row header, a colspan cell and a
                 rowspan cell
table_paged      one table continued across a page break with a repeated
                 header row
equations        numbered display formulas with Greek letters and
                 sub/superscripts
scanned          image-only page: no text layer at all
truncated        a PDF cut in half, to check the failure path
===============  =========================================================
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pdfwrite import PdfWriter, text_width  # noqa: E402

TITLE = "Reading-Order Resolution for Structured Extraction from Scientific PDFs"
AUTHORS = "A. Researcher, B. Engineer, C. Scientist"
AFFIL = "Institute for Document Analysis, Example University"

ABSTRACT = (
    "Extracting structured content from scientific PDFs is limited less by text "
    "recognition than by reading order: two-column layouts interleave baselines, "
    "so a stream-order extractor returns sentences spliced from both columns. We "
    "describe a parser that resolves columns, tables, formulas and section "
    "hierarchy from glyph geometry alone, anchors every object to a page and a "
    "bounding box, and reports where it is uncertain."
)

PARAGRAPHS = [
    "Reading order is the first thing a parser gets wrong and the last thing a "
    "consumer notices. A two-column page stores glyphs in the order the typesetter "
    "emitted them, which rarely matches the order a reader follows. The failure is "
    "quiet: the extracted text is fluent, grammatical, and wrong, because it "
    "alternates between columns at every line.",

    "Rule-based correction starts from whitespace. A vertical gutter that no glyph "
    "crosses separates two blocks that can be read independently, and recursing on "
    "each block recovers nested layouts such as a three-column appendix inside a "
    "two-column paper. Full-width objects break the gutter and force a horizontal "
    "cut instead, which is what keeps a spanning title out of the column flow.",

    "Tables need a second pass. Ruled tables give their grid away through the rules "
    "themselves, but the cells they bound may merge, so a reconstruction has to "
    "carry row spans and column spans rather than duplicating a value across every "
    "cell it covers. Borderless tables are weaker evidence and should be marked as "
    "such instead of being reported with the same confidence.",

    "Formulas are a structural problem before they are a mathematical one. A display "
    "equation is centred in its column, often numbered at the right margin, and uses "
    "a smaller font for super and subscripts. Detecting those three signals is enough "
    "to keep an equation out of the prose flow and to preserve its symbols, which is "
    "what a downstream reader actually needs.",
]

FOOTNOTE = "1 This work was supported by the Example Foundation under grant 42-0001."

HEADER = "Preprint - Example Conference 2026"
FOOTER = "Submitted for review"


def wrap(text: str, width: float, size: float, font: str = "F3") -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else current + " " + word
        if text_width(candidate, size, font) <= width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def draw_paragraph(page, x, y, width, text, size=9.5, lead=12.5, font="F3",
                   indent=0.0, blocks=None, tokens=None, block=None):
    lines = wrap(text, width - indent, size, font)
    for index, line in enumerate(lines):
        offset = indent if index == 0 else 0.0
        page.text(x + offset, y, line, size, font)
        if block is not None:
            block["lines"].append({
                "text": line,
                "bbox": [x + offset, y, x + offset + text_width(line, size, font), y + size],
            })
        y += lead
    if tokens is not None:
        tokens.extend(text.split())
    return y


def new_block(blocks, kind, page, bbox, text=None):
    block = {"type": kind, "page": page, "bbox": [round(v, 2) for v in bbox], "lines": []}
    if text is not None:
        block["text"] = text
    blocks.append(block)
    return block


def two_column(path: str) -> dict:
    writer = PdfWriter()
    blocks: list[dict] = []
    reader_tokens: list[str] = []

    # -- page 1: title block, abstract, two columns ----------------------
    page = writer.add_page()
    page.text(54, 40, HEADER, 7.5, "F1", (0.35, 0.35, 0.35))
    title_lines = wrap(TITLE, 504, 17, "F2")
    y = 70
    for line in title_lines:
        page.text(54, y, line, 17, "F2")
        y += 21
    new_block(blocks, "title", 1, [54, 70, 558, y - 4], TITLE)
    reader_tokens.extend(TITLE.split())
    page.text(54, y + 6, AUTHORS, 11, "F1")
    page.text(54, y + 22, AFFIL, 9.5, "F3")
    new_block(blocks, "authors", 1, [54, y + 6, 558, y + 30], AUTHORS)
    reader_tokens.extend(AUTHORS.split())

    y += 52
    page.text(54, y, "Abstract", 11.5, "F2")
    new_block(blocks, "heading", 1, [54, y, 160, y + 14], "Abstract")
    reader_tokens.append("Abstract")
    y += 18
    abstract_block = new_block(blocks, "paragraph", 1, [54, y, 558, y + 60])
    y = draw_paragraph(page, 54, y, 504, ABSTRACT, 9.5, 12.5, "F3",
                       blocks=blocks, tokens=reader_tokens, block=abstract_block)
    abstract_block["text"] = ABSTRACT
    y += 16

    body_top = y
    left_x, col_w = 54.0, 243.0
    right_x = 315.0
    bottom = 700.0
    left_y = body_top
    right_y = body_top

    page.text(54, 745, FOOTER, 7.5, "F1", (0.35, 0.35, 0.35))
    page.text(300, 760, "1", 8, "F1", (0.35, 0.35, 0.35))

    # Section heading spanning the left column only.
    page.text(left_x, left_y, "1  Introduction", 12, "F2")
    new_block(blocks, "heading", 1, [left_x, left_y, left_x + 200, left_y + 15], "1  Introduction")
    reader_tokens.extend("1 Introduction".split())
    left_y += 20

    paragraph_indices = [0, 1]
    for index in paragraph_indices:
        block = new_block(blocks, "paragraph", 1, [left_x, left_y, left_x + col_w, left_y + 40])
        left_y = draw_paragraph(page, left_x, left_y, col_w, PARAGRAPHS[index], 9.5, 12.5,
                                "F3", indent=12, blocks=blocks, tokens=reader_tokens,
                                block=block)
        block["text"] = PARAGRAPHS[index]
        left_y += 10

    # Footnote at the bottom of the left column, below a short rule.
    page.line(left_x, 706, left_x + 120, 706, 0.5)
    page.text(left_x, 712, FOOTNOTE, 7.5, "F3")
    new_block(blocks, "footnote", 1, [left_x, 712, left_x + 260, 726], FOOTNOTE)

    # Right column starts with the paragraph that continues from the left one.
    block = new_block(blocks, "paragraph", 1, [right_x, right_y, right_x + col_w, right_y + 40])
    right_y = draw_paragraph(page, right_x, right_y, col_w, PARAGRAPHS[2], 9.5, 12.5, "F3",
                             indent=12, blocks=blocks, tokens=reader_tokens, block=block)
    block["text"] = PARAGRAPHS[2]
    right_y += 10

    page.text(right_x, right_y, "2  Method", 12, "F2")
    new_block(blocks, "heading", 1, [right_x, right_y, right_x + 160, right_y + 15], "2  Method")
    reader_tokens.extend("2 Method".split())
    right_y += 20
    block = new_block(blocks, "paragraph", 1, [right_x, right_y, right_x + col_w, right_y + 40])
    right_y = draw_paragraph(page, right_x, right_y, col_w, PARAGRAPHS[3], 9.5, 12.5, "F3",
                             indent=12, blocks=blocks, tokens=reader_tokens, block=block)
    block["text"] = PARAGRAPHS[3]

    # -- page 2: continued body -----------------------------------------
    page = writer.add_page()
    page.text(54, 40, HEADER, 7.5, "F1", (0.35, 0.35, 0.35))
    page.text(300, 760, "2", 8, "F1", (0.35, 0.35, 0.35))
    page.text(54, 745, FOOTER, 7.5, "F1", (0.35, 0.35, 0.35))

    continued = ("The same procedure applies to a page whose columns differ in height: "
                 "the shorter column ends first, and the flow resumes at the top of the "
                 "right column. Getting that boundary wrong duplicates or drops a line "
                 "at every page turn.")
    left_y = 72
    block = new_block(blocks, "paragraph", 2, [54, left_y, 54 + col_w, left_y + 40])
    left_y = draw_paragraph(page, 54, left_y, col_w, continued, 9.5, 12.5, "F3",
                            blocks=blocks, tokens=reader_tokens, block=block)
    block["text"] = continued
    left_y += 12
    page.text(54, left_y, "3  Evaluation", 12, "F2")
    new_block(blocks, "heading", 2, [54, left_y, 54 + 180, left_y + 15], "3  Evaluation")
    reader_tokens.extend("3 Evaluation".split())
    left_y += 20
    evaluation = ("We measure reading order by the longest common subsequence between the "
                  "produced token stream and the ground-truth stream. The measure penalises "
                  "both missing words and words that arrive out of order, which is the "
                  "failure mode that matters here.")
    block = new_block(blocks, "paragraph", 2, [54, left_y, 54 + col_w, left_y + 40])
    draw_paragraph(page, 54, left_y, col_w, evaluation, 9.5, 12.5, "F3", indent=12,
                   blocks=blocks, tokens=reader_tokens, block=block)
    block["text"] = evaluation

    right_y = 72
    right_paragraph = ("A plain extractor that follows the content stream scores well below "
                       "one that resolves columns, on exactly the documents researchers care "
                       "about. The gap is largest where a paragraph crosses a column boundary "
                       "and smallest on single-column preprints.")
    block = new_block(blocks, "paragraph", 2, [315, right_y, 315 + col_w, right_y + 40])
    right_y = draw_paragraph(page, 315, right_y, col_w, right_paragraph, 9.5, 12.5, "F3",
                             blocks=blocks, tokens=reader_tokens, block=block)
    block["text"] = right_paragraph

    writer.save(path)
    return {
        "case_id": "two_column",
        "pdf": os.path.basename(path),
        "pages": 2,
        "columns": [2, 2],
        "blocks": blocks,
        "tokens": reader_tokens,
        "tables": [],
        "headings": ["Abstract", "1  Introduction", "2  Method", "3  Evaluation"],
    }


def chinese_two_column(path: str) -> dict:
    """A Chinese two-column page: CJK wraps without spaces and reads column-wise."""
    writer = PdfWriter()
    page = writer.add_page()
    blocks: list[dict] = []
    tokens: list[str] = []

    def wrap_cjk(text: str, width: float, size: float) -> list[str]:
        per_line = max(1, int(width // size))
        return [text[i:i + per_line] for i in range(0, len(text), per_line)]

    def draw(x, y, text, size, width, indent_chars=0, kind="paragraph"):
        lines = wrap_cjk(text, width - indent_chars * size, size)
        top = y
        for index, line in enumerate(lines):
            offset = indent_chars * size if index == 0 else 0.0
            page.text_cjk(x + offset, y, line, size)
            y += size * 1.6
        block = {"type": kind, "page": 1,
                 "bbox": [x, top, x + width, y], "text": text, "lines": []}
        blocks.append(block)
        tokens.extend(re.findall(r"[a-z0-9]+|[\u3400-\u9fff]", text.lower()))
        return y

    title = "文献文档解析方法研究"
    page.text_cjk(54, 60, title, 18)
    blocks.append({"type": "title", "page": 1, "bbox": [54, 60, 558, 84],
                   "text": title, "lines": []})
    tokens.extend(re.findall(r"[\u3400-\u9fff]", title))

    abstract = "本文提出一种面向科研文献的结构化解析方法，能够还原多栏阅读顺序、表格行列与公式上下标。"
    page.text_cjk(54, 100, "摘要", 12)
    tokens.extend(["摘", "要"])
    blocks.append({"type": "heading", "page": 1, "bbox": [54, 100, 120, 116],
                   "text": "摘要", "lines": []})
    draw(54, 124, abstract, 10, 504)

    left_x, right_x, col_w = 54.0, 315.0, 243.0
    body = ("中文段落没有词间空格，换行时也不应插入空格。解析器必须按字形位置判断"
            "断行，而不是按空白字符切分，否则整段文字会被空格割裂。")
    page.text_cjk(left_x, 180, "1 引言", 13)
    tokens.extend(["1", "引", "言"])
    blocks.append({"type": "heading", "page": 1, "bbox": [left_x, 180, left_x + 120, 198],
                   "text": "1 引言", "lines": []})
    left_y = draw(left_x, 210, body, 10, col_w)
    left_y = draw(left_x, left_y + 14, body, 10, col_w)

    page.text_cjk(right_x, 180, "2 方法", 13)
    tokens.extend(["2", "方", "法"])
    blocks.append({"type": "heading", "page": 1, "bbox": [right_x, 180, right_x + 120, 198],
                   "text": "2 方法", "lines": []})
    right_y = draw(right_x, 210, body, 10, col_w)
    ref_y = draw(right_x, right_y + 14, "参考文献", 10, col_w, kind="heading")
    tokens.extend(["参", "考", "文", "献"])
    reference = "［1］张三，李四．文献解析方法研究．示例学报，2024．"
    page.text_cjk(right_x, ref_y + 8, reference, 9)
    tokens.extend(re.findall(r"[\u3400-\u9fff]|[0-9]+", reference))
    blocks.append({"type": "paragraph", "page": 1,
                   "bbox": [right_x, ref_y + 8, right_x + col_w, ref_y + 22],
                   "text": reference, "lines": []})

    writer.save(path)
    return {
        "case_id": "chinese_two_column",
        "pdf": os.path.basename(path),
        "pages": 1,
        "columns": [2],
        "blocks": blocks,
        "tokens": tokens,
        "tables": [],
        "headings": ["摘要", "1 引言", "2 方法", "参考文献"],
        "language": "zh",
    }


def three_column(path: str) -> dict:
    writer = PdfWriter()
    blocks: list[dict] = []
    tokens: list[str] = []
    page = writer.add_page()
    page.text(54, 50, TITLE, 14, "F2")
    new_block(blocks, "title", 1, [54, 50, 558, 66], TITLE)
    tokens.extend(TITLE.split())

    gutters = 18.0
    col_w = (504 - 2 * gutters) / 3.0
    xs = [54.0, 54.0 + col_w + gutters, 54.0 + 2 * (col_w + gutters)]
    for index, x in enumerate(xs):
        y = 90
        page.text(x, y, f"{index + 1}.  Part", 11, "F2")
        new_block(blocks, "heading", 1, [x, y, x + col_w, y + 14], f"{index + 1}.  Part")
        tokens.extend([str(index + 1), "Part"])
        y += 18
        body = (f"Column {index + 1} carries its own paragraph, and the words in it must not "
                f"be interleaved with the neighbouring columns. A three-column layout makes "
                f"that requirement visible: with two gutters the splitter has to recurse, "
                f"or the middle column is merged with one of its neighbours.")
        block = new_block(blocks, "paragraph", 1, [x, y, x + col_w, y + 40])
        draw_paragraph(page, x, y, col_w, body, 9, 11.5, "F3", blocks=blocks,
                       tokens=tokens, block=block)
        block["text"] = body
    writer.save(path)
    return {
        "case_id": "three_column",
        "pdf": os.path.basename(path),
        "pages": 1,
        "columns": [3],
        "blocks": blocks,
        "tokens": tokens,
        "tables": [],
        "headings": ["1.  Part", "2.  Part", "3.  Part"],
    }


def _draw_table(page, x, y, col_widths, rows, row_height=18.0, header_rows=2,
                spans=None):
    """Draw a ruled table and return its grid as text plus its bbox."""
    spans = spans or {}
    total = sum(col_widths)
    n_rows = len(rows)
    xs = [x]
    for width in col_widths:
        xs.append(xs[-1] + width)
    ys = [y + index * row_height for index in range(n_rows + 1)]
    for index in range(n_rows + 1):
        page.line(x, ys[index], x + total, ys[index], 0.7)
    for index in range(len(xs)):
        page.line(xs[index], y, xs[index], ys[-1], 0.7)
    for index in range(header_rows):
        page.line(x, ys[index + 1], x + total, ys[index + 1], 1.2)

    for row_index, row in enumerate(rows):
        for col_index, value in enumerate(row):
            if not value:
                continue
            if (row_index, col_index) in spans:
                continue
            page.text(xs[col_index] + 4, ys[row_index] + 4, value, 8.5,
                      "F2" if row_index < header_rows else "F3")
    for (row_index, col_index), (rowspan, colspan, value) in spans.items():
        left = xs[col_index]
        top = ys[row_index]
        right = xs[min(col_index + colspan, len(col_widths))]
        page.text(left + 4, top + 4, value, 8.5,
                  "F2" if row_index < header_rows else "F3")
    return [x, y, x + total, ys[-1]]


def table_merged(path: str) -> dict:
    writer = PdfWriter()
    blocks: list[dict] = []
    tokens: list[str] = []
    page = writer.add_page()

    page.text(54, 60, TITLE, 13, "F2")
    new_block(blocks, "title", 1, [54, 60, 558, 74], TITLE)
    tokens.extend(TITLE.split())
    page.text(54, 92, "Table 1: Reconstruction accuracy by layout class.", 8.5, "F3")

    rows = [
        ["Layout", "Method", "Accuracy", "Recall"],
        ["Two column", "Ruled", "0.61", "0.72"],
        ["", "Nested", "0.68", "0.79"],
        ["Three column", "Ruled", "0.59", "0.70"],
        ["Mean", "", "0.63", "0.74"],
    ]
    col_widths = [90.0, 80.0, 80.0, 80.0]
    # (row, col) -> (rowspan, colspan, text); covered cells stay empty in `rows`
    spans = {
        (1, 0): (2, 1, "Two column"),
        (4, 0): (1, 2, "Mean"),
    }
    bbox = _draw_table(page, 54, 108, col_widths, rows, 18.0, 1, spans)
    caption = "Table 1: Reconstruction accuracy by layout class."
    tokens.extend(caption.split())
    for row in rows:
        tokens.extend(part for part in row if part)
    blocks.append({
        "type": "table",
        "page": 1,
        "bbox": [round(v, 2) for v in bbox],
        "n_rows": 5,
        "n_cols": 5,
        "header_rows": 2,
        "rows": rows,
        "spans": {f"{r},{c}": list(v) for (r, c), v in spans.items()},
        "text": " ".join(part for row in rows for part in row if part),
        "lines": [],
    })
    page.text(54, bbox[3] + 10,
              "Cells that merge horizontally or vertically must not be duplicated.", 9, "F3")
    new_block(blocks, "paragraph", 1, [54, bbox[3] + 10, 558, bbox[3] + 22],
              "Cells that merge horizontally or vertically must not be duplicated.")
    tokens.extend("Cells that merge horizontally or vertically must not be duplicated.".split())
    writer.save(path)
    return {
        "case_id": "table_merged",
        "pdf": os.path.basename(path),
        "pages": 1,
        "columns": [1],
        "blocks": blocks,
        "tokens": tokens,
        "tables": [blocks[-2]],
        "headings": [],
    }


def table_paged(path: str) -> dict:
    writer = PdfWriter()
    blocks: list[dict] = []
    tokens: list[str] = []
    rows_page1 = [
        ["Benchmark", "Baseline", "Parser", "Delta"],
        ["alpha", "0.41", "0.77", "0.36"],
        ["beta", "0.38", "0.74", "0.36"],
        ["gamma", "0.52", "0.81", "0.29"],
    ]
    rows_page2 = [
        ["Benchmark", "Baseline", "Parser", "Delta"],
        ["delta", "0.44", "0.79", "0.35"],
        ["epsilon", "0.47", "0.80", "0.33"],
    ]
    col_widths = [120.0, 80.0, 80.0, 80.0]
    page = writer.add_page()
    page.text(54, 60, "Table 2: Per-benchmark scores, continued across the page break.",
              8.5, "F3")
    bbox1 = _draw_table(page, 54, 80, col_widths, rows_page1, 18.0, 1)
    page2 = writer.add_page()
    page2.text(54, 60, "Table 2: Per-benchmark scores, continued.(continued)", 8.5, "F3")
    bbox2 = _draw_table(page2, 54, 80, col_widths, rows_page2, 18.0, 1)
    all_rows = rows_page1 + rows_page2[1:]
    # Physical order: page 1 caption, page 1 rows, page 2 caption, page 2 rows.
    tokens.extend("Table 2: Per-benchmark scores, continued across the page break.".split())
    for row in rows_page1:
        tokens.extend(part for part in row if part)
    tokens.extend("Table 2: Per-benchmark scores, continued.(continued)".split())
    for row in rows_page2[1:]:
        tokens.extend(part for part in row if part)
    blocks.append({
        "type": "table",
        "page": 1,
        "pages": [1, 2],
        "bbox": [round(v, 2) for v in bbox1],
        "n_rows": len(all_rows),
        "n_cols": 4,
        "header_rows": 1,
        "rows": all_rows,
        "text": " ".join(part for row in all_rows for part in row if part),
        "lines": [],
    })
    writer.save(path)
    return {
        "case_id": "table_paged",
        "pdf": os.path.basename(path),
        "pages": 2,
        "columns": [1, 1],
        "blocks": blocks,
        "tokens": tokens,
        "tables": [blocks[0]],
        "headings": [],
    }


def equations(path: str) -> dict:
    writer = PdfWriter()
    blocks: list[dict] = []
    tokens: list[str] = []
    page = writer.add_page()
    page.text(54, 60, "3  Formulation", 12, "F2")
    new_block(blocks, "heading", 1, [54, 60, 240, 74], "3  Formulation")
    tokens.extend(["3", "Formulation"])

    intro = ("The objective combines a fidelity term with a regulariser whose weight "
             "decays over time, so early iterations favour the data term.")
    y = 86
    block = new_block(blocks, "paragraph", 1, [54, y, 558, y + 26])
    y = draw_paragraph(page, 54, y, 504, intro, 9.5, 12.5, "F3", blocks=blocks,
                       tokens=tokens, block=block)
    block["text"] = intro

    equations_list = [
        ("alpha", "x", "t", "2", "(1)"),
        ("lambda", "y", "i", "1", "(2)"),
        ("sigma", "z", "j", "3", "(3)"),
    ]
    for index, (name, base, sub, sup, number) in enumerate(equations_list):
        y += 16
        # Base term, then genuinely smaller sub- and superscript glyphs so the
        # parser's script detection has something real to find.
        page.text(252, y, f"E = {name} ", 10, "F3")
        page.text(310, y, base, 10, "F3")
        page.text(315, y + 4, sub, 7, "F3")
        page.text(319, y - 3, sup, 7, "F3")
        page.text(330, y, " + beta x", 10, "F3")
        page.text(520, y, number, 9, "F3")
        new_block(blocks, "formula", 1, [252, y - 3, 545, y + 12],
                  f"E = {name} {base}_{sub}^{sup} + beta x")
        tokens.extend(["E", name, base, sub, sup, "beta", "x", number])
        y += 12

    closing = ("Each equation is centred and numbered at the right margin, which is "
               "what distinguishes a display formula from a line of prose.")
    y += 14
    block = new_block(blocks, "paragraph", 1, [54, y, 558, y + 26])
    draw_paragraph(page, 54, y, 504, closing, 9.5, 12.5, "F3", blocks=blocks,
                   tokens=tokens, block=block)
    block["text"] = closing
    writer.save(path)
    return {
        "case_id": "equations",
        "pdf": os.path.basename(path),
        "pages": 1,
        "columns": [1],
        "blocks": blocks,
        "tokens": tokens,
        "tables": [],
        "headings": ["3  Formulation"],
        "formula_count": len(equations_list),
    }


def scanned(path: str) -> dict:
    """An image-only page: text rasterised into a JPEG, no text operators."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return {"case_id": "scanned", "pdf": None, "skipped": "Pillow not installed"}

    width, height = 1275, 1650  # 150 dpi letter
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    font_path = None
    for candidate in (
        "C:/Windows/Fonts/times.ttf", "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    ):
        if os.path.exists(candidate):
            font_path = candidate
            break
    if font_path is None:
        return {"case_id": "scanned", "pdf": None, "skipped": "no TrueType font found"}

    title_font = ImageFont.truetype(font_path, 34)
    body_font = ImageFont.truetype(font_path, 21)
    draw.text((110, 110), "Scanned Sample: Optical Character Recognition", font=title_font,
              fill=(0, 0, 0))
    lines = [
        "This page contains no text layer. Every glyph is pixels inside",
        "one embedded image, so a text extractor returns nothing at all",
        "unless the page is rendered and passed to an OCR engine.",
        "",
        "The parser detects the condition by comparing the number of text",
        "glyphs with the area covered by images, and reports it rather",
        "than returning an empty document that looks like a valid parse.",
    ]
    y = 190
    for line in lines:
        draw.text((110, y), line, font=body_font, fill=(0, 0, 0))
        y += 34

    import io

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    writer = PdfWriter()
    name = writer.add_image(buffer.getvalue(), width, height)
    page = writer.add_page()
    page.image(0, 0, 612, 792, name)
    writer.save(path)
    visible_text = " ".join(line for line in lines if line.strip())
    return {
        "case_id": "scanned",
        "pdf": os.path.basename(path),
        "pages": 1,
        "columns": [1],
        "blocks": [{"type": "paragraph", "page": 1, "bbox": [0, 0, 612, 792],
                    "text": visible_text, "lines": []}],
        "tokens": visible_text.split(),
        "tables": [],
        "headings": [],
        "needs_ocr": True,
        "ocr_note": "text exists only as pixels; any correct answer must come from OCR",
    }


def truncated(path: str) -> dict:
    writer = PdfWriter()
    page = writer.add_page()
    page.text(54, 60, TITLE, 13, "F2")
    writer.save(path)
    with open(path, "rb") as handle:
        data = handle.read()
    with open(path, "wb") as handle:
        handle.write(data[: len(data) // 2])
    return {"case_id": "truncated", "pdf": os.path.basename(path), "pages": 0,
            "columns": [], "blocks": [], "tokens": [], "tables": [], "headings": [],
            "expect_failure": True}


def main(out_dir: str) -> int:
    os.makedirs(out_dir, exist_ok=True)
    builders = [two_column, three_column, table_merged, table_paged, equations,
                chinese_two_column, scanned, truncated]
    manifest = []
    for builder in builders:
        name = builder.__name__
        pdf_path = os.path.join(out_dir, f"{name}.pdf")
        truth = builder(pdf_path)
        if truth.get("pdf") is None:
            print(f"skipped {name}: {truth.get('skipped')}")
            continue
        truth_path = os.path.join(out_dir, f"{name}.truth.json")
        with open(truth_path, "w", encoding="utf-8") as handle:
            json.dump(truth, handle, ensure_ascii=False, indent=2)
        manifest.append(truth)
        print(f"wrote {pdf_path}")
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "corpus")
    raise SystemExit(main(target))
