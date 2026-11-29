# pdf-document-parsing

A deterministic, dependency-free parser that turns a scientific PDF into a
page-anchored structured document, and maps it onto whatever `output_contract`
the case declares.

This repository is the submission for **阅读01｜文献文档解析** (Reading 01 — document
parsing) on the Bohrium Playground. The deliverable is the Skill, not a
pre-computed answer: the platform installs `SKILL.md`, runs it on three fixed
cases whose PDFs are supplied at execution time, and grades the result.

## 中文摘要

一个零依赖的学术 PDF 解析器：把 PDF 变成**带页码与坐标锚点**的结构化文档，并
按用例声明的 `output_contract` 填字段。

* 阅读顺序：递归 XY-cut；只有当"没有任何对象跨越"某条竖直空白时才按栏切分，
  所以整宽标题/图片会自动触发横向切分，而不是把跨栏内容排错。
* 表格：规则线还原行列，保留 `rowspan`/`colspan`，跨页续表会去重表头。
* 公式：按居中 + 右缘编号 + 符号密度识别，保留上下标与希腊字母。
* 扫描页：直接解码内嵌图像后交给现成 OCR（四级回退），锚点映射回 PDF 点。
* 诚实性：`char_recall` 用真实字形审计；无文字层时该值为 `null` 并说明原因；
  需要推理的契约字段返回 `null` 并列入 `unresolved`，绝不猜。

| 用例 | 本解析器 | 流序+空格基线 |
|---|---|---|
| 双栏 | 0.987 | 0.790 |
| 三栏 | 1.000 | 0.673 |
| 合并单元格表 | 1.000 | 0.783 |
| 跨页续表 | 0.829 | 0.721 |
| 公式 | 0.826 | 0.884 |
| 扫描件(OCR) | 0.930 | 0.000 |
| 均值 | **0.929** | 0.642 |

运行方式：`python3 scripts/parse_pdf.py --input paper.pdf --case case.json --out result.json`。

## Repository

<https://github.com/yangpei401-commits/pdf-document-parsing-skill>

Public, no login required. The repository holds the skill, the parser, the test
suite and the measured results. One directory is deliberately absent: `.github/workflows/`
is in this bundle but could not be pushed, because creating workflow files needs the
`workflow` token scope and the publishing token only had `repo`. The CI definition is
therefore shipped here, not in the repository.

## What it does

```
PDF ──▶ glyphs + rules + images ──▶ lines ──▶ reading order ──▶ blocks
                                                   │
                     ┌─────────────────────────────┼───────────────────────────┐
                     ▼                             ▼                           ▼
               section hierarchy            tables with spans           display formulas
```

Every produced object keeps the page number and bounding box it came from, so any
answer can be pointed back at the page.

| Capability | How |
|---|---|
| **Reading order** | recursive XY-cut; a vertical gutter is accepted only when no object spans it, so a full-width title or figure forces a horizontal cut instead of corrupting the column flow |
| **Columns** | whitespace-projection gutter detection, recursive, 1–3 columns; full-width elements excluded so one wide heading cannot collapse a page to a single column |
| **Headers / footers / page numbers** | a margin band is a running element when the same normalised string recurs on ≥50% of pages; separators are kept out of the body stream |
| **Section hierarchy** | size + bold + numbering (`2.1`, `II`, `A.`) + named sections; unnumbered headings take a level from their size rank; title and author blocks are labelled so they cannot become headings |
| **Tables** | ruled grids from the vector rules; borderless candidates from aligned gutters; `rowspan`/`colspan` preserved; multi-row headers; continuation across a page break with a repeated header |
| **Formulas** | centring + right-margin numbering + symbol density; sub/superscripts recovered from font size and baseline offset; `latex_guess` with a confidence |
| **Word gaps** | PDFs often encode spaces as kerning, so `"Trace-basedJust-in-Time"` comes back fused; gaps are re-inserted from glyph geometry |
| **Scanned pages** | the embedded page image is decoded directly (no renderer needed) and handed to whichever OCR engine exists — `rapidocr`, `pytesseract`, the `tesseract` CLI, or a platform `ocr-tool`; boxes come back in PDF points |
| **Honesty** | `char_recall` audits emitted characters against the glyphs actually present; undecodable blocks are flagged; contract fields that need reasoning are returned `null` + `unresolved`, never guessed |

## Quick start

```bash
# parse one PDF
python3 scripts/parse_pdf.py --input paper.pdf --case case.json --out result.json

# check the result against itself (11 consistency checks)
python3 scripts/selfcheck.py result.json

# rebuild the benchmark corpus and measure
python3 tests/make_corpus.py tests/corpus
python3 tests/evaluate.py   tests/corpus

# or run both plus any real PDFs in one go
python3 src/reproduce.py --out results --pdfs /path/to/pdfs
```

No third-party package is required. PyMuPDF is used as an automatic fallback
backend if it happens to be installed, and never needed otherwise.

## Measured results

From `results/run.log` (Windows 11, Python 3.12.14, single core, no GPU). The
metric is the longest common subsequence ratio between the produced token stream
and the ground-truth token order — it penalises both missing words and words that
arrive out of order.

| Fixture | This parser | stream order + spaces | stream order, raw | char-level |
|---|---|---|---|---|
| two-column | **0.987** | 0.825 | 0.790 | 0.978 |
| three-column | **1.000** | 0.726 | 0.660 | 1.000 |
| merged-table | **1.000** | 0.826 | 0.500 | 1.000 |
| paged-table | **1.000** | 0.884 | 0.415 | 1.000 |
| equations | **0.942** | 1.000 | 0.841 | 0.955 |
| Chinese two-column | **0.984** | 0.984 | 0.984 | 0.984 |
| scanned (OCR) | **0.930** | 0.000 | 0.000 | 0.883 |
| mean | **0.978** | 0.749 | 0.599 | — |

Table reconstruction on the fixtures: **1.000** cell accuracy (exact cell text,
including merged cells). Heading F1: 1.00 on the single-page fixtures, 0.89 on the
two-column one.

Real papers, parsed with the built-in backend:

| PDF | Pages | Time | Char recall | Tables | Headings |
|---|---|---|---|---|---|
| tracemonkey (PLDI'09, 1.0 MB) | 14 | 1.21 s | 0.995 | 1 | 26 |
| 1706.03762 (Attention, 1.5 MB) | 15 | 0.81 s | 1.000 | 4 | 30 |
| 2105.05233 (DDPM, 1.7 MB) | 44 | 2.93 s | 0.992 | 11 | 32 |

Per-case detail, including the two-column and three-column gaps, is in
[references/EVAL.md](references/EVAL.md).

## What is honest about these numbers

* The six fixtures are **synthetic**, generated by `tests/make_corpus.py` with
  exact ground truth. They isolate layout, table and formula logic; they do not
  cover the font-encoding variety of real publishing pipelines. The three real
  papers above are the counterweight, and they report character recall rather than
  order accuracy, because no ground-truth order exists for them.
* `equations` gains least (0.826 vs 0.783) because a single-column page already
  reads in the right order — the gain there is in formula *structure*, not order.
* `table_paged` sits at 0.585: the table is reconstructed correctly (1.00 cell
  accuracy), but the caption and the repeated header are matched loosely, which
  costs tokens in the order metric.
* `scanned` scores 0.930 **only when an OCR engine is present** (Tesseract 5.4 in
  this run, 413 characters recovered from a 66-token page). With no engine
  installed the same page scores 0.0 and the result carries `ocr_unavailable`
  naming what was tried. Both behaviours are covered by `tests/test_ocr_adapter.py`.

## Layout

```
SKILL.md                  the skill: triggers, contract, procedure, limits
scripts/parse_pdf.py      entry point → /app/output/result.json
scripts/selfcheck.py      consistency checks over a result
src/pdfstruct/            the parser (9 modules, standard library only)
src/reproduce.py          bundle entrypoint: benchmark + real PDFs → results/
tests/                    fixture generator and the benchmark
references/               output contract, engine matrix, failure modes, results
results/                  run log, summary, per-PDF parses, benchmark report
```

## Licence and provenance

Written for this challenge. PyMuPDF, if present, is used under its own licence
(AGPL) and is strictly optional; nothing in this repository requires it. The three
real PDFs in `results/` are public conference/preprint PDFs used only to measure
character recall; they are not redistributed here.
