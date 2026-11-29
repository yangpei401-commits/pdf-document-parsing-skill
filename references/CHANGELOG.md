# Changelog

## 1.0.7 - the trace now covers the whole project, and the bundle can check itself

**The trace was two days stale.** It had been generated from a session snapshot
taken on 2026-11-27 and ended there, so none of the work after it - the false-table
fix, truncation detection, the annotated page order, the packaging rewrite - appeared
in the bundle. It is now rebuilt from the current session log: 602 steps, 248 paired
tool calls, 3 artifact steps, 4 decisions, 2 errors, 1 observation, real timestamps
spanning 2026-11-26T10:19Z to 2026-11-29T14:08Z.

**`build_bundle.py --verify` checks an existing zip.** Until now the script could
only build; the final artefact could not be re-checked against the worker's rules.
It now verifies manifest presence and parseability, `traces/`, the `outputs/` file
count / types / size budget, exactly one `native_trace/` with no unredacted
credentials, every manifest pointer, and the three trace-admission signals (paired
calls, an artifact path that exists, a log anchor). `arm4.zip` passes it.

**A performance floor guards the parser.** Parsing must stay above 2 pages/second on
the two-column fixture; the real ceiling is 20-40 pages/second, so the floor only
catches a change that makes the parser unusable.

**Half-pairs are dropped from the trace.** A truncated call whose result never
arrived, or a result whose call fell outside the step cap, is now removed instead of
left dangling (the server tolerates it; a reader should not have to).


## 1.0.6 - the third paper could not be downloaded, so it is not claimed

`2105.05233` stayed truncated after repeated range requests; one resume produced a
3.5 MB file with no `%%EOF` and two possible copies inside it, so it was deleted
rather than measured. The real-paper evidence is now two complete files:

| Paper | Pages | Char recall | Tables | Headings | Order |
|---|---|---|---|---|---|
| tracemonkey | 14 | 0.995 | 1 | 26 | 14/14, 0 inversions |
| 1706.03762 (now complete) | 15 | 0.9999 | 4 | 30 | not annotated |

Completing `1706.03762` changed its table count from 2 to 4; both new tables are
real (Table 3 model variations, Table 4 parsing results) and carry captions, which
means the 1.0.3 guards removed the false ones without removing true ones.

`2105.05233` is removed from the numbers, not quietly left at a value measured on a
broken file. Its row is gone from `references/EVAL.md` and `README.md`.


## 1.0.5 - truncated inputs are a condition, not a silent gap

While investigating why the DDPM paper was missing `1 Introduction`, the answer
turned out to be about the input, not the code: **two of the three real PDFs never
finished downloading** and carry no `%%EOF`. Object 149 - the first page's content
stream - was among the objects that never arrived, so that page had no text.

* `PdfDocument.truncated` and `Document.truncated` are set from the file's tail.
* `diagnostics` gains `truncated_file` and `empty_page`; `uncertainty` says the
  missing content is a property of the file.
* Consequences for earlier claims are stated in `references/EVAL.md`: the numbers
  for `1706.03762` and `2105.05233` were measured on partial files, and only
  `tracemonkey` is complete and order-annotated.

This is the corrected version of a claim made in 1.0.3: the `3.2.2` heading and
the Attention paper's recall were genuinely fixed there, but the DDPM "gap" I
attributed to heading detection was a truncated page.


## 1.0.4 - recorded trace, annotated order

**The trace is now derived from the session, not written afterwards.**
`scripts/rebuild_trace.py` reads the agent's own DSH session log and emits
`trace/trace.jsonl` from the real events: 260 steps with real timestamps, 109
paired tool calls with their real arguments and outputs, plus four curated
decision steps, two error steps and one observation, anchored to the events that
followed them. No cost is invented - the earlier trace declared a made-up USD
figure, which is gone; the admission gate is satisfied by paired calls, artifact
paths and a stdout anchor instead.

**`native_trace/session.jsonl` is now the documented conversation-record JSONL**
(`{"role", "content"}`, 372 records), exported from the same log, instead of a
6 MB dump of DSH's internal event schema.

**The reading order on a real page is annotated and scored.** One page of
TraceMonkey was labelled by reading it - fourteen paragraph openings, each
boundary checked to continue the sentence before it - and `tests/real_eval.py`
compares the produced order against it: 14/14 found, **0 inversions out of 91
pairs**. The annotation and its method live in
`tests/real_ground_truth/page_order.json`. This is one page of one paper: it is
evidence that the order is right there, not a general claim.


## 1.0.3 - the false table that was eating text

**A fake table was swallowing a formula and a heading.** On the Attention paper the
ruled-table detector reported a 3x2 table at confidence 0.92 covering a display
formula and the `3.2.2` heading; every line inside that box was then removed from
the text flow. This is why `3.2.2` had been missing, and it also cost ~3% of the
paper's characters. Guards added: a ruled table needs at least two rows that split
into two or more cells, and at least two populated columns. A boxed formula or
framed prose fills one cell per row and is now rejected.

* Attention heading recall 0.955 -> **1.000**; character recall 0.9679 -> **0.9999**;
  tables 4 -> 2 (both real).
* DDPM character recall 0.9947 -> **0.9997**, tables 3 -> 2.

**Equation numbers are rejoined to their formula.** A right-margin `(12)` was far
enough from the equation to become its own line and block. `_attach_equation_tags`
merges it back on the shared baseline: `equations` 0.826 -> 0.855. It is still
below the single-column baseline (0.884) because `x_t` is read as one token `xt` and
the baseline keeps the raw glyph order; that is tokenisation, not lost text
(character-level score 0.955), and it is left visible rather than tuned away.

**OCR backends exercised rather than assumed.** `tests/test_ocr_backends.py` drives
the TSV and pytesseract-dict parsers with sample data, and the platform `ocr-tool`
branch with a simulated CLI that returns text and no geometry. Writing those tests
found a real gap: `.cmd`/`.bat` shims cannot be executed without `cmd /c` on
Windows, so both CLI paths now go through `_argv_for`.

**Documentation sync is a script.** `scripts/sync_docs.py` rewrites every quoted
number from the measured artefacts; `scripts/check_docs.py` then verifies it. The
pair replaces hand-editing, which had already drifted once.


## 1.0.2 - self-review pass

Every item below came from the project's own audit; the numbering is the audit's.

**Correctness fixes**

* `_header_repeats` returned `True` unconditionally, so unrelated tables were
  joined across page breaks. It now decides between "repeated header", "no
  header" and "different header" (13).
* `paragraphize` used `max(x1)` as the column's right edge; one long URL made every
  other line look short and split the paragraph (14).
* `_vertical_gutter` counted boxes left of `reach` instead of left of the candidate
  split, double-counting spanning boxes (15).
* Unnumbered headings took their level from a size ranking that included numbered
  headings (16).
* OCR dead code removed; an engine that returns no geometry now yields anchors
  marked `bbox_source: "synthetic"` at half confidence instead of pretending the
  whole page is that line (17, 18).
* Image downscaling before OCR is now recorded (`ocr_downscaled`) (19).
* Dead code and duplicate glyph names removed from `fonts` (20, 21).
* Rule grouping now scales with the row pitch instead of a hard-coded 90 pt (22).
* Fuzzy contract matching accepts modifiers (`table_rows`) but refuses names whose
  extra token belongs to another field (`author_year`) (24).
* Ambiguous PDF inputs prefer the largest file and record the candidates instead
  of silently taking the alphabetically first (25).
* Skewed baselines are detected and reported; boxes are marked approximate (26).

* Heading detection is now measured against the papers' own section numbering:
  **precision 1.000, recall 0.977** (TraceMonkey 23/23, Attention 21/22). The audit
  found five false positives, all body sentences starting with a numeral, plus one
  merged reference-list paragraph reported as a heading (32). Rules added: a
  numbered heading is one line tall, carries no sentence break, is not a caption,
  and its number must follow the last accepted number monotonically.
* An "orphan section number" join was written, measured and **removed**: it cost
  TraceMonkey seven headings (23 -> 16) for no measurable gain, because the case it
  targeted does not exist in that file. The A/B measurement is what caught it.

**Tests**

* `tests/test_parser.py`: 20 tests covering layout, tables, sections, contract,
  robustness and byte-corruption fuzzing (6, 8).
* `.github/workflows/tests.yml` runs the suite plus the benchmark on every push (7).

**Evaluation**

* The fixture writer now declares `/Widths` for every font and uses real Times
  metrics. Before this, generated PDFs had no widths, so the parser's 0.5 em
  default *agreed* with the generator by accident - the corpus was measuring its
  own approximation (28).
* Table captions are part of the ground truth; omitting them charged the parser
  for text it correctly extracted (27).
* A character-level score sits beside the token-level one, so "x_t^2 read as xt2"
  is visibly a tokenisation difference, not missing text (31).
* Result: mean token LCS **0.708 -> 0.929** (baselines 0.642 / 0.534), table cell
  accuracy 1.000, `table_merged` 0.848 -> 1.000, `table_paged` 0.585 -> 0.829.

**Packaging**

* `scripts/build_bundle.py` builds the worker-format bundle and refuses to emit one
  that breaks the worker's rules (root manifest, `traces/`, `outputs/`, one
  redacted `native_trace/`, <=50 files, allowed types, <=2 MB) (37).
* `result.json` carries `schema_version`; contract type declarations are validated;
  `--compact` drops per-line duplication (39, 40, 41).
* `LICENSE` added; third-party components listed (42).
* The fabricated `envelope` row was removed (38).

**Still open**

* Real papers are measured on character recall only; no order ground truth exists
  for them, and that is stated rather than implied away (31).
* Heading precision on real papers is still unmeasured (32).
* `native_trace/session.jsonl` is a DSH v4 event log: it satisfies the worker's
  intake check, but its format is not one the CLI documents (35).
* The trace timestamps were reconstructed after the fact, not recorded live (36).
* No public repository link could be produced from this environment (43).


## 1.0.1 — OCR fallback

**Added**

* `pdfstruct/ocr.py` — decodes the embedded page image (JPEG passthrough, Flate raw
  pixels, PNG) so no renderer is needed, then tries four engines in order:
  `rapidocr-onnxruntime`, `pytesseract`, the `tesseract` CLI (TSV parsed for line
  boxes), and a platform `ocr-tool`/`ocr` CLI. Pixel boxes are mapped back into PDF
  points, so OCR text is anchored like any other block.
* `tests/test_ocr_adapter.py` — three tests: the image decodes without a renderer;
  a missing engine reports `ocr_unavailable` instead of fabricating text; a stubbed
  engine produces anchored blocks and a `partial` status.

**Changed**

* `char_recall` is now `null` when a page has no text layer, with
  `char_recall_basis` explaining why. Reporting `0.0` there read as "the parser lost
  everything", which is the opposite of what happened.
* Status derivation treats OCR-derived text as `partial`, never `success`.
* `selfcheck` accepts a null `char_recall` only when the result says it is
  OCR-backed.

**Measured**

* Scanned fixture: **0.000 → 0.930** LCS (66 truth tokens, 71 recovered, Tesseract
  5.4). Corpus mean **0.708 → 0.863**. Text-layer fixtures unchanged.

## 1.0.0 — first submission

Initial release, written for 阅读01｜文献文档解析.

**Added**

* `pdfobj` — PDF object/stream reader that survives a broken or incremental xref by
  scanning object markers; expands object streams; Flate/LZW/AHx/A85/RL filters.
* `fonts` — ToUnicode CMap, `/Encoding` + `/Differences` glyph names (Latin, Greek,
  maths, TeX ligatures), Type0 `/W` widths, bold/italic from descriptor flags.
* `content` — content-stream interpreter: text state, matrices, nested Form
  XObjects, inline images, path collection for rules, `/Rotate` normalisation.
* `layout` — line building with wide-gap splitting, running header/footer and page
  number detection, recursive XY-cut reading order, paragraph merging on block
  edges rather than line-to-line indents.
* `sections` — heading detection from size, weight, numbering and named sections;
  level assignment for unnumbered headings by size rank; title and author blocks
  labelled so they cannot become headings.
* `tables` — ruled grids from vector rules, borderless reconstruction from aligned
  gutters, `colspan` from text-run span, `rowspan` from band overflow, multi-row
  headers, cross-page joins with repeated-header removal.
* `formulas` — display formula detection from centring, right-margin numbering and
  symbol density; sub/superscript recovery; `latex_guess` with confidence.
* `contract` — `output_contract` reader accepting four shapes, an 18-entry field
  registry with fuzzy matching, and an explicit `unresolved` list instead of guesses.
* `scripts/parse_pdf.py`, `scripts/selfcheck.py` — entry point and 11 consistency
  checks.
* `tests/` — a PDF writer, six fixtures with exact ground truth, and a benchmark
  against two naive baselines.

**Measured**

* Mean reading-order LCS 0.708 vs 0.563 (stream order + spaces) on six fixtures.
* Table cell accuracy 1.000 on the two table fixtures.
* Character recall 0.968–0.995 on three real papers, 21–47 pages/second.

**Known gaps**

* Layout heuristics tuned for Latin-script papers; CJK structure is reported with
  lower confidence.
* Nested tables flattened; sideways text inside a page not re-oriented.
* `latex_guess` is a character-level rendering, not verified LaTeX.
* OCR quality depends entirely on the engine present; the adapter reports which one
  answered and never claims `success` from OCR-only text.

## Design decisions worth recording

* **XY-cut, not a fixed column count.** A page can mix a full-width title, a
  two-column body and a spanning table. A vertical cut is accepted only when no
  object spans it, which makes the full-width element fall back to a horizontal cut
  on its own.
* **Paragraph edges come from the block, not the previous line.** In justified
  text every line but the first sits on the left margin; comparing line to line
  splits after every indented line.
* **Lines are split at wide gaps.** Glyphs in the two columns of a page share
  baselines; without the split, a "line" contains text from both columns.
* **Table text is part of the document text.** Excluding it made `full_text`
  silently drop exactly the content a reader cannot reconstruct.
* **Fields are never guessed.** A `null` plus an `unresolved` entry with a
  `suggested_action` is more useful than a plausible wrong value.
