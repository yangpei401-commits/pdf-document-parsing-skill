# Engines and detection

The parser is layered so that the expensive, dependency-bound part (getting glyphs
out of a PDF) is separable from the reasoning part (layout, tables, sections).

```
engine.py      ──▶ PageData: glyphs[], rules[], images[]
                   glyph = {text, x0, y0, x1, y1, size, font, bold, italic, hidden, guessed}
content.py     ──▶ the built-in interpreter that produces the above
pdfobj.py      ──▶ objects, page tree, stream filters
fonts.py       ──▶ codes → Unicode, glyph advances, bold/italic flags
```

Everything downstream of `PageData` is backend-agnostic.

## Backends

| Backend | Requires | Used when | Notes |
|---|---|---|---|
| `builtin` | standard library | always, first | own PDF reader, content-stream interpreter, font decoding; no rendering |
| `pymupdf` | PyMuPDF | `--backend pymupdf`, or automatically if `builtin` fails under `auto` | accurate and fast; used as a cross-check when installed |

`auto` (the default) tries `builtin` first and falls back to PyMuPDF only on
failure, so a run does not depend on which packages the image happens to carry.

## What the built-in reader supports

* **Objects** — recovered by scanning `N G obj` markers rather than trusting the
  xref table, so incrementally-updated and slightly broken files still open.
  Compressed object streams (`/Type /ObjStm`) are expanded and never overwrite an
  object found uncompressed.
* **Filters** — Flate (with PNG predictors), LZW, ASCIIHex, ASCII85, RunLength.
  Image codecs (DCT, JPX, JBIG2, CCITT) are left encoded; only stencil masks would
  care.
* **Text state** — `Tf Tc Tw Tz TL Ts Tr`, `Td TD Tm T*`, `Tj TJ ' "`, `q/Q/cm`,
  nested Form XObjects (recursed with their own matrix and resources), inline
  images skipped.
* **Fonts** — Type1, TrueType, Type3 metrics and Type0/CID. Decoding prefers
  `/ToUnicode`, then `/Encoding` + `/Differences` glyph names (an AGL subset with
  Latin, Greek, maths and TeX ligatures), then a named base encoding. Advances come
  from `/Widths` or `/W`; a missing width falls back to the font descriptor or
  0.5 em and is marked `guessed`.
* **Coordinates** — glyph quads are transformed by the text matrix × CTM, then
  flipped to a top-left origin. `/Rotate` 90/180/270 is applied to every box and
  the page box is swapped accordingly.

## What it deliberately does not do

* No rasterisation, so no rendering-based OCR and no visual table detection.
* No encryption cracking: a user password fails; owner-password-only files open
  with a warning in `document.warnings`.
* No semantic font repair beyond the glyph-name tables: a font whose codes have no
  mapping produces `encoding_suspect` blocks rather than plausible-looking text.

## Adding an engine

Implement `open_pdf(path) -> Document` with `Document.pages` of `PageData`, then
register it in `engine.open_pdf`. The layout, table, section and formula modules
need no change — they only see glyph boxes and rules.
