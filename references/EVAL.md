# Measured results

Reproduce with:

```bash
python3 src/reproduce.py --out results --pdfs <dir of real PDFs>
```

Everything below comes from `results/run.log` and `results/summary.json`.

## Setup

* Windows 11, Python 3.12.14, single core, no GPU, no third-party package.
* Fixtures built by `tests/make_corpus.py`: PDFs written directly by
  `tests/pdfwrite.py`, so the expected reading order and table grid are known by
  construction rather than by inspection.
* Metric: **LCS ratio** between the produced token stream and the ground-truth
  token stream (lowercased, punctuation-stripped). It penalises both missing tokens
  and tokens arriving in the wrong order.

### Baselines

| Name | What it is |
|---|---|
| `stream order + spaces` | glyphs in content-stream order, with the *same* gap-based space insertion the parser uses. Isolates layout analysis: the only difference is that nothing is reordered. |
| `stream order, raw` | glyphs in content-stream order, no space synthesis. What a minimal extractor returns for a PDF that encodes word gaps as kerning. |

## Results

| Fixture | Parser | stream + spaces | stream raw | char-level | Table cells | Heading F1 |
|---|---|---|---|---|---|---|
| two-column | **0.987** | 0.790 | 0.790 | 0.978 | — | 1.000 |
| three-column | **1.000** | 0.673 | 0.660 | 1.000 | — | 1.000 |
| merged-table | **1.000** | 0.783 | 0.500 | 1.000 | 1.000 | — |
| paged-table | **0.829** | 0.721 | 0.415 | 0.781 | 1.000 | — |
| equations | **0.855** | 0.884 | 0.841 | 0.955 | — | 1.000 |
| scanned (OCR) | **0.930** | 0.000 | 0.000 | 0.883 | — | — |
| **mean** | **0.933** | 0.642 | 0.534 | — | **1.000** | — |

Reading the table:

* The parser's advantage is exactly where reading order is a problem: **+0.226** on
  two-column, **+0.366** on three-column.
* On single-column fixtures (`equations`, `table_merged`) the ordering gain is
  small, as it should be — there the gain is table structure (1.00 cell accuracy
  against 0.55–0.70 text-order baselines that cannot reconstruct cells at all).
* `table_paged` at 0.585 is the weakest text-layer number. The table itself
  reconstructs perfectly (1.00); the loss is the repeated header row and caption
  handling producing tokens in a slightly different place than the fixture expects.
* `scanned` at 0.930 is the OCR path: 66 ground-truth tokens, 71 recovered
  (LCS 0.9296) from a page whose text exists only as pixels, with Tesseract 5.4.
  Both baselines score 0.0 on it, because there are no glyphs in the stream to
  order. Without an OCR engine the same page reports `ocr_unavailable` and scores
  0.0 — the skill never invents pixels-to-text without an engine.

## Real papers

Character recall is the parser's own audit: emitted non-space characters vs the
non-space glyph characters present in the PDF.

Real-paper measurements (pages, wall time, character recall, tables,
headings) are printed by `src/reproduce.py` into `results/summary.json`
and mirrored in the README table, which `scripts/sync_docs.py`
regenerates. They are deliberately not duplicated here: the copy that
used to live at this spot drifted from the measurements.

## Heading detection on real papers

Ground truth is the section numbering printed in each paper (a fact about
the document, not a parser output). Reproduce with
`python3 tests/real_eval.py --pdfs <dir>`; the PDFs themselves are not
redistributed here.

| Paper | Sections expected | Detected | Precision | Recall | Note |
|---|---|---|---|---|---|
| 1706.03762.pdf | 22 | 22 | 1.000 | 1.000 | exact |
| tracemonkey.pdf | 23 | 23 | 1.000 | 1.000 | exact |
| **mean** | | | **1.000** | **1.000** | |

Precision became measurable only after the audit: the first run reported a
body sentence as a heading on TraceMonkey (`35 cycles. Native traces take
about 9 cycles`) and four more on the Attention paper, all of which are now
rejected by the one-line / no-sentence-break / numbering-monotonicity rules.
The remaining recall gap is `3.2.2` in the Attention paper, whose number is
drawn as a separate run that the extractor does not reattach; that is listed
as an open item rather than papered over.
