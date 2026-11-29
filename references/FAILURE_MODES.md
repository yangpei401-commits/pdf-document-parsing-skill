# Failure modes

Each entry says what breaks, what the output looks like, and what to do. The
principle throughout: a reported limitation is worth more than a silent guess.

## Detected and reported

| # | Condition | Signal in the result | Action |
|---|---|---|---|
| 1 | No text layer (scanned page) | OCR is attempted on the embedded image; `diagnostics` carries `ocr_used` with the engine, or `ocr_unavailable` naming what was tried; `char_recall` is `null` | cite the OCR blocks; if unavailable, report the page as not recoverable — never fabricate |
| 2 | Truncated / corrupt file | `status: failed`, `error: PdfError: no pages found`, `traceback` | quote the error; do not retry the same file |
| 3 | Font with no Unicode mapping | `blocks[].encoding_suspect: true`, `confidence: 0.4` | do not quote those blocks; give page + bbox instead |
| 4 | Borderless table | `tables[].source: "whitespace"`, `confidence: 0.55` | verify cells against the page image |
| 5 | Reading-order back-jump | `quality.order_violations > 0` | inspect `blocks_in_reading_order` for that page |
| 6 | Contract field needs reasoning | `fields[x] = null` + `unresolved` entry | answer from `structure`, cite the anchor |
| 7 | Encrypted, owner password only | `document.warnings` mentions `/Encrypt` | proceed, but expect partial text |
| 8 | User-password encrypted | `status: failed` | cannot be read; report it |
| 9 | Sideways text inside a horizontal page | glyphs flagged `rotated` | not re-oriented; treat as a figure label |

## Known accuracy limits

* **Table continuation** — joined only when column boundaries agree within 12 pt,
  the continuation starts within the top 140 pt of the next page, and the header
  either repeats or is absent. A table continued after a figure, or with a changed
  column width, stays split.
* **Merged cells** — `colspan` is derived from the run of bands a text run touches,
  `rowspan` from a cell whose text extends into the next row band by >35%.
  A vertically merged cell whose text sits high in its band can be missed.
* **Nested tables** — flattened; an inner grid is not represented.
* **Multi-line headers** — `header_rows` counts rows that are entirely bold. A
  header distinguished only by a rule is reported as `header_rows: 0` and the first
  row is data.
* **Footnotes** — recognised by small type below 72% of page height, optionally
  under a short rule. Footnotes placed in a normal-size font are treated as body.
* **Headings** — named and numbered headings are reliable; unnumbered, same-size,
  non-bold headings are not detected at all (deliberate: a false heading damages
  the outline more than a missing one).
* **Non-Latin scripts** — layout is script-agnostic, but the heading word lists and
  reference numbering are Latin-tuned. CJK documents get structure and text, with
  lower-confidence headings.
* **OCR** — only as good as the engine present. Tesseract on a clean 150 dpi scan
  recovered 71 of 66 expected tokens (0.930 LCS); poor scans, rotated pages,
  handwriting and non-Latin scripts will do worse, and the engine's own confidence
  is carried per line. OCR text never yields `status: success`.
* **Formula semantics** — no parsing of the mathematics. `latex_guess` is a
  character-level rendering; it is not a verified transcription.

## Operational

| Situation | Behaviour |
|---|---|
| Very large PDF | `--max-pages N` bounds the work; the result then reports fewer pages |
| Only a fragment of the text needed | `--max-pages` plus per-page `blocks` is cheaper than a full parse |
| Repeated runs | deterministic; the same input bytes give byte-identical `structure` |
| Out of memory on a huge document | the object scan holds the file in memory; split the PDF first |

## What a run must never do

* Fill a contract field with a plausible value.
* Drop a block without recording it in `diagnostics`.
* Report `success` when `char_recall < 0.95`.
* Present `latex_guess` as verified LaTeX.
