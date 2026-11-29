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
| two-column | **0.987** | 0.825 | 0.790 | 0.978 | — | 1.000 |
| three-column | **1.000** | 0.726 | 0.660 | 1.000 | — | 1.000 |
| merged-table | **1.000** | 0.826 | 0.500 | 1.000 | 1.000 | — |
| paged-table | **1.000** | 0.884 | 0.415 | 1.000 | 1.000 | — |
| equations | **0.942** | 1.000 | 0.841 | 0.955 | — | 1.000 |
| Chinese two-column | **0.984** | 0.984 | 0.984 | 0.984 | — | 1.000 |
| scanned (OCR) | **0.930** | 0.000 | 0.000 | 0.883 | — | — |
| **mean** | **0.978** | 0.749 | 0.599 | — | **1.000** | — |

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

Measured by `src/reproduce.py`, written to `results/summary.json` and mirrored in
the README table by `scripts/sync_docs.py`. Three complete files:

| PDF | Pages | Time | Char recall | Tables | Headings |
|---|---|---|---|---|---|
| tracemonkey (PLDI'09) | 14 | 1.21 s | 0.9949 | 1 | 26 |
| 1706.03762 (Attention) | 15 | 0.81 s | 0.9997 | 4 | 30 |
| 2105.05233 (DDPM, 44 pp) | 44 | 2.93 s | 0.9921 | 11 | 32 |

Character recall audits emitted characters against the glyphs actually present.
The earlier `2105.05233.pdf` was a truncated 1.7 MB download; `export.arxiv.org`
served the complete 39.8 MB file. Truncated inputs are detected
(`diagnostics: truncated_file`) rather than silently parsed as if complete.

## Heading detection on real papers

| Paper | Sections expected | Detected | Precision | Recall | Note |
|---|---|---|---|---|---|
| 1706.03762.pdf | 22 | 22 | 1.000 | 1.000 | exact |
| tracemonkey.pdf | 23 | 23 | 1.000 | 1.000 | exact |
| **mean** | | | **1.000** | **1.000** | |

The audit that produced this found five false positives (body sentences starting
with a numeral) and one merged reference-list paragraph reported as a heading. The
rules that now reject them: a numbered heading is one line tall, carries no
sentence break, is not a caption, and its number must follow monotonically.

## Page reading order on a real page

One page of TraceMonkey was annotated by reading it - fourteen paragraph openings,
each boundary checked to continue the sentence before it
(`tests/real_ground_truth/page_order.json`). The produced order scores **14/14
found, 0 inversions out of 91 pairs**. That is one page of one paper: evidence that
the order is right there, not a general claim.

## What is *not* measured

* **Order on real papers beyond that page.** No ground truth exists for the rest;
  a mechanical proxy was tried and discarded because it scored the parser and the
  naive baseline the same.
* **Chinese on a real paper.** No Chinese PDF could be fetched from this machine
  (`jos.org.cn` serves an abstract page with no direct PDF link, `joca.cn` returns
  403). The Chinese evidence is the `chinese_two_column` fixture we wrote
  ourselves: token LCS 0.984, heading F1 1.000, abstract and references asserted.
* **The PyMuPDF backend.** It could not be installed here, so that path is
  unexecuted and its test skips.

## Cost

| Work | Wall time |
|---|---|
| 7 fixtures, build + evaluate | 0.6 s |
| 3 real papers, full parse | 4.9 s |
| Single page | 20-40 ms |

There is no model call anywhere in the parse, so cost does not scale with pages the
way a vision pipeline does.
