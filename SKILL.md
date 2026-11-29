---
name: pdf-document-parsing
description: "Parse a scientific PDF into a page-anchored structured document — correct multi-column reading order, section hierarchy, tables with merged cells and page continuations, numbered display formulas, figures, footnotes and references — then map the result onto a case's output_contract. Trigger on: 'read this paper', 'parse the PDF', 'extract the structure', 'extract the tables', 'get the sections', 'what does the paper say', '文献文档解析', '解析这篇 PDF', '提取表格/章节/公式', or any task where a PDF is the input and a structured or located answer is required."
---

# PDF Document Parsing

Turn a PDF into structure that can be checked. Everything this skill returns is
anchored: every paragraph, table, formula and figure carries a **page number** and
a **bounding box** in PDF points (top-left origin), so any claim can be pointed at
the page region it came from.

The parser is deterministic Python with **no required third-party package**. It
does not call a model. Its job is to remove the mechanical uncertainty from
reading a PDF (order, table shape, what is a heading) so that whatever reasons
over the output — you, another agent, or a grader — is working from the page
rather than from a guess.

## When to use this

Use it whenever a PDF is the input:

* "read / parse / summarise this paper", "extract its sections / tables / equations"
* "what are the authors / the abstract / the title"
* "which table reports X", "quote the sentence on page N"
* any case that declares an `output_contract` over a PDF input
* 文献文档解析、按结构抽取、表格还原、章节层级、公式保留

Do **not** use it to judge scientific correctness. It reports structure and text,
not whether a claim is true.

## Inputs

| Input | Required | Default | Notes |
|---|---|---|---|
| PDF path | yes | — | `--input`; otherwise discovered from `case.json` or `*.pdf` in `/input` |
| `case.json` | no | `/input/case.json` | supplies `case_id`, `task`, `output_contract` |
| `task.md` | no | `/input/task.md` | free-text instruction; copied into the result |
| output path | no | `/app/output/result.json` | where the result document is written |

## Run it

Paths below are relative to the directory this `SKILL.md` is installed in. If the
resources were not installed beside it, the bundle keeps them under `outputs/`, so
`outputs/scripts/parse_pdf.py` is the same entry point.

```bash
python3 scripts/parse_pdf.py \
    --input /input/paper.pdf \
    --case  /input/case.json \
    --task  /input/task.md \
    --out   /app/output/result.json \
    --work  /app/work
```

Then check the result before using or submitting it:

```bash
python3 scripts/selfcheck.py /app/output/result.json
```

`selfcheck` exits non-zero if the result contradicts itself (missing contract
field, page number out of range, malformed bbox, ragged table, low recall). Treat
a failing check as a reason to report a partial result, not as something to edit
away.

## Output

`result.json` has exactly the keys below. `fields` mirrors the case's
`output_contract` **by name**; `structure` is the full parse.

```jsonc
{
  "case_id": "…",                     // echoed from case.json
  "status": "success|partial|failed|needs_review",
  "task": "…",                        // the instruction as given
  "input":  {"path": "…", "pages": 14, "backend": "builtin", "output_contract": ["title", "…"]},
  "fields": {"title": "…", "tables": [ … ]},   // one key per contract field
  "unresolved": [{"field": "…", "reason": "…", "suggested_action": "…"}],
  "structure": {
    "document": {"title", "authors", "pages", "metadata", "body_font_size_pt", "warnings"},
    "layout":   {"margins": {…}, "pages": [{"page": 1, "columns": 2, "column_boxes": [[…]],
                                            "blocks_in_reading_order": ["p1b1", "…"]}]},
    "outline":  [{"title": "2  Method", "level": 1, "number": "2", "page": 3, "bbox": [x0,y0,x1,y1]}],
    "blocks":   [{"id": "p3b7", "type": "paragraph|table|figure|formula",
                  "page": 3, "bbox": […], "text": "…", "column": 0,
                  "lines": [{"page": 3, "bbox": […], "text": "…"}]}],
    "tables":   [{"page": 5, "bbox": […], "n_rows": 4, "n_cols": 3, "header_rows": 1,
                  "rows": [[{"text": "Method", "colspan": 1, "rowspan": 2}, …]],
                  "markdown": "| … |", "source": "ruled|whitespace", "confidence": 0.92,
                  "caption": {"number": "1", "caption": "…"}}],
    "figures":  [{"page": 2, "bbox": […], "caption": {"number": "1", "text": "…"}}],
    "formulas": [{"page": 4, "number": "3", "text": "E = αx_t²", "latex_guess": "…",
                  "confidence": 0.8}],
    "references": [{"label": "12", "text": "…", "page": 9, "bbox": […]}] 
  },
  "evidence":    {"anchors": "…", "quality": {…}, "diagnostics": [ … ]},
  "uncertainty": ["character recall 0.983: …", "…"],
  "runtime":     {"skill": "pdf-document-parsing", "version": "1.0.0", "elapsed_s": 0.6}
}
```

## How to read the result

1. **Check `status` and `uncertainty` first.** They say what the parser is unsure
   about. `partial` is a real answer, not a failure.
2. **`fields`** answers the contract directly. A `null` value always has a matching
   entry in `unresolved` explaining why — read `suggested_action` and go to
   `structure` for it rather than inferring a value.
3. **Cite from `structure`.** Quote `blocks[].text` and give `page` + `bbox`. For
   tables use `tables[].rows` (cells carry `rowspan`/`colspan`; covered cells are
   marked, so a merged cell is not duplicated). For formulas use
   `formulas[].text`, and `latex_guess` if you need LaTeX.
4. **`quality`** is the parser's own audit: `char_recall` compares emitted
   characters against the glyphs actually in the PDF. `0.98` means ~2% of
   characters were not placed into a block — look at `diagnostics` before quoting.

## Procedure

Follow this order; each step exists because skipping it causes a specific error.

1. **Locate the input.** If `case.json` names files, use them; otherwise the first
   `*.pdf` under `/input`. If there is no PDF, stop and report `failed` with the
   searched paths — never invent content.
2. **Run the parser once**, unflagged. Read `status`, `quality.char_recall` and
   `uncertainty`.
3. **If `char_recall < 0.9`**, the text layer is incomplete (scanned pages, broken
   font encoding, or clipped content). Go to *Failure handling* before trusting
   any field.
4. **Fill the contract.** Use `fields` as-is. For each `unresolved` entry, answer
   from `structure` with the anchor, and say in your answer which page you used.
5. **Verify** with `selfcheck.py`. Report a failing check rather than editing the
   JSON.
6. **Report** the answer plus `status`, the page anchors, and the uncertainty
   notes that apply. A one-line "parsed 14 pages, recall 0.983, 2 tables, table 2
   is a borderless reconstruction" is what makes the answer auditable.

## Failure handling

| Symptom | Meaning | What to do |
|---|---|---|
| `status: failed`, `error` mentions "no pages found" | truncated/corrupt file | Report the error; do not retry blindly. Quote `error` verbatim. |
| `char_recall: 0`, `diagnostics` mentions no text layer | scanned / image-only page | See *Scanned pages* below. Report `partial`, never fabricate. |
| `encoding_suspect` blocks | font has no usable Unicode mapping | Do not quote those blocks. Say which page and give the bbox. |
| table `confidence < 0.7` | borderless reconstruction | Verify cells against the page before using numbers. |
| `order_violations` > 0 in `quality` | reading order back-jumped | Read that page's `blocks_in_reading_order` and check the column assignment. |
| many `unresolved` fields | contract asks for reasoning, not extraction | Answer from `structure`; the parser deliberately does not guess. |

Never raise `char_recall` or fill a field to make the result look complete. The
grader reads `uncertainty`; a hidden gap scores worse than a declared one.

## Scanned pages

A scanned page is an image XObject, so no renderer is needed to read it: the
embedded image is decoded directly (JPEG passes through, Flate becomes raw pixels)
and handed to whichever OCR engine exists. Engines are tried in this order and the
one that answered is recorded in `diagnostics`:

| Order | Engine | Needs |
|---|---|---|
| 1 | `rapidocr` (`rapidocr-onnxruntime`) | pip package only, models ship in the wheel |
| 2 | `pytesseract` | Python package **and** the `tesseract` binary |
| 3 | `tesseract` CLI | the binary; TSV output is parsed for line boxes |
| 4 | `ocr-tool` / `ocr` | a platform-provided CLI, invoked best-effort |

OCR text becomes normal `blocks` with per-line `bbox`, `source: "ocr"` and the
engine name, so it can be cited like any other block. `char_recall` becomes `null`
(no glyphs exist to audit against) and `status` is `partial` — OCR output is never
reported as `success`.

When no engine is present the page yields no text and `diagnostics` carries
`ocr_unavailable` naming what was tried. The honest answer is then "page N is
image-only; text not recoverable in this environment", plus the image bbox — never
a guess at the pixels. Check availability yourself with:

```bash
python3 -c "import sys; sys.path.insert(0,'src'); from pdfstruct.ocr import available_engines; print(available_engines() or 'no OCR engine')"
```

## Limits (state these when they matter)

* **Two-pass tables**: a table split across a page break is joined only when column
  boundaries agree within 12 pt and the continuation starts near the top of the
  next page.
* **Formulas**: detection and symbol preservation, not LaTeX semantics.
  `latex_guess` is a rendering aid with a confidence, not a verified transcription.
* **Rotated pages**: `/Rotate` 90/180/270 is applied to coordinates. Text rotated
  *within* a horizontal page (sideways figure labels) is flagged, not re-oriented.
* **Nested tables** inside cells are flattened.
* **Encrypted PDFs** with a user password cannot be opened; owner-password-only
  files are opened and reported in `document.warnings`.
* **Language**: layout analysis is script-agnostic, but heading heuristics
  (`Abstract`, `Introduction`, …) and reference numbering are tuned for Latin-script
  papers. For CJK documents, rely on font-size headings and report lower confidence.

## Resources

| Path | Purpose |
|---|---|
| `scripts/parse_pdf.py` | the entry point; finds inputs, writes `result.json` |
| `scripts/selfcheck.py` | 11 consistency checks over a result |
| `src/pdfstruct/pdfobj.py` | dependency-free PDF object/stream reader |
| `src/pdfstruct/fonts.py` | ToUnicode / Encoding / glyph-name decoding |
| `src/pdfstruct/content.py` | content-stream interpreter → positioned glyphs |
| `src/pdfstruct/layout.py` | lines, margins, columns, XY-cut reading order, paragraphs |
| `src/pdfstruct/sections.py` | heading detection and hierarchy |
| `src/pdfstruct/tables.py` | ruled and borderless tables, spans, page joins |
| `src/pdfstruct/formulas.py` | display formulas, sub/superscripts |
| `src/pdfstruct/ocr.py` | OCR fallback: decodes the embedded page image, tries four engines, maps boxes to points |
| `src/pdfstruct/contract.py` | `output_contract` → `result.json` fields |
| `tests/make_corpus.py` | fixture PDFs with exact ground truth |
| `tests/evaluate.py` | benchmark: this parser vs two naive baselines |
| `references/` | output contract, engine matrix, failure modes, measured results |
