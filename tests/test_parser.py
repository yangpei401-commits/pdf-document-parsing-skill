"""Regression tests for the parser itself.

Before this file the repository tested only the OCR adapter; layout, tables,
sections and the contract layer were checked by hand. Each test here pins a
behaviour that was either broken or is easy to break again.

Run: python3 -m unittest tests.test_parser -v
"""

from __future__ import annotations

import json
import os
import random
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)

import make_corpus                                    # noqa: E402
from pdfstruct.contract import build_result, resolve_field   # noqa: E402
from pdfstruct.engine import open_pdf                 # noqa: E402
from pdfstruct.layout import (LayoutBox, Line, join_glyphs,   # noqa: E402
                              paragraphize, xy_cut)
from pdfstruct.pdfobj import PdfError                 # noqa: E402
from pdfstruct.pipeline import parse_document         # noqa: E402
from pdfstruct.sections import detect_sections        # noqa: E402


def _line(text, x0, y0, x1, size=10.0, page=1):
    """Build a Line without going through glyph extraction."""
    from pdfstruct.content import Glyph
    glyphs = []
    width = max(0.1, (x1 - x0) / max(1, len(text)))
    for index, char in enumerate(text):
        gx = x0 + index * width
        glyphs.append(Glyph(char, (gx, y0, gx + width, y0 + size * 0.9), size,
                            "Test", False, False, False, False, index, y0 + size * 0.8,
                            "#000000"))
    return Line(glyphs, page)


class CorpusMixin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pdfstruct-test-")
        cls.paths = {}
        for builder in (make_corpus.two_column, make_corpus.three_column,
                        make_corpus.table_merged, make_corpus.table_paged,
                        make_corpus.equations, make_corpus.chinese_two_column,
                        make_corpus.scanned, make_corpus.truncated):
            path = os.path.join(cls.tmp, f"{builder.__name__}.pdf")
            truth = builder(path)
            if truth.get("pdf"):
                cls.paths[builder.__name__] = path

    def parse(self, name):
        return parse_document(open_pdf(self.paths[name]))


class LayoutTest(CorpusMixin):
    def test_two_column_page_has_two_columns(self):
        parsed = self.parse("two_column")
        self.assertEqual(parsed["layout"]["pages"][0]["columns"], 2)

    def test_three_column_page_has_three_columns(self):
        parsed = self.parse("three_column")
        self.assertEqual(parsed["layout"]["pages"][0]["columns"], 3)

    def test_reading_order_never_goes_backwards_within_a_column(self):
        parsed = self.parse("two_column")
        previous = {}
        for block in parsed["blocks"]:
            if block["type"] != "paragraph":
                continue
            key = (block["page"], block.get("column"))
            top = block["bbox"][1]
            if key in previous:
                self.assertGreaterEqual(top + 2.0, previous[key],
                                        f"block {block['id']} jumps back up the page")
            previous[key] = min(previous.get(key, top), top)

    def test_paragraph_does_not_span_the_gutter(self):
        parsed = self.parse("two_column")
        gutters = parsed["layout"]["pages"][0]["column_boxes"]
        self.assertEqual(len(gutters), 2)
        split = (gutters[0][1] + gutters[1][0]) / 2.0
        page_width = parsed["layout"]["pages"][0]["width_pt"]
        for block in parsed["blocks"]:
            if block["type"] != "paragraph":
                continue
            x0, _, x1, _ = block["bbox"]
            if (x1 - x0) > 0.6 * page_width:
                continue  # full-width front matter legitimately spans
            self.assertFalse(x0 < split < x1,
                             f"block {block['id']} crosses the column gutter")

    def test_one_long_line_does_not_split_the_paragraph(self):
        """A single wide line must not redefine the column's right edge."""
        lines = [
            _line("first line that runs to the margin as usual", 50, 100, 400),
            _line("https://example.org/a/very/long/url/that/breaks/the/edge", 50, 112, 700),
            _line("third line back to the normal measure of the column", 50, 124, 400),
            _line("last line of the same paragraph ends early here", 50, 136, 320),
        ]
        paragraphs = paragraphize(lines)
        self.assertEqual(len(paragraphs), 1, "the long URL split the paragraph")

    def test_gutter_with_a_spanning_box_is_not_a_column_split(self):
        boxes = [LayoutBox("line", None, 50, 100, 300, 110),
                 LayoutBox("line", None, 50, 120, 300, 130),
                 LayoutBox("line", None, 320, 100, 550, 110),
                 LayoutBox("line", None, 320, 120, 550, 130)]
        self.assertGreaterEqual(len(xy_cut(boxes)), 4)
        boxes.append(LayoutBox("line", None, 50, 140, 550, 150))  # spans both columns
        ordered = xy_cut(boxes)
        # With a spanning line the page cannot be cut vertically at the top
        # level; the spanning line must come after the two top blocks.
        self.assertEqual(ordered[-1].y0, 140)

    def test_word_gaps_are_synthesised(self):
        from pdfstruct.content import Glyph
        glyphs = [Glyph("a", (0, 0, 5, 10), 10, "T", False, False, False, False, 1, 10, "#000"),
                  Glyph("b", (20, 0, 25, 10), 10, "T", False, False, False, False, 2, 10, "#000")]
        text, inserted = join_glyphs(glyphs)
        self.assertEqual(text, "a b")
        self.assertEqual(inserted, 1)


class CjkTest(CorpusMixin):
    def test_chinese_document_reports_its_language(self):
        parsed = self.parse("chinese_two_column")
        self.assertEqual(parsed["document"]["language"], "zh")

    def test_chinese_lines_join_without_a_space(self):
        """CJK wraps mid-sentence; joining with a space corrupts the text."""
        lines = [
            _line("中文段落没有词间空格", 54, 210, 200, size=10),
            _line("换行时也不应插入空格", 54, 226, 200, size=10),
        ]
        paragraphs = paragraphize(lines)
        self.assertEqual(len(paragraphs), 1)
        self.assertIn("中文段落没有词间空格换行时也不应插入空格", paragraphs[0]["text"])
        self.assertNotIn("空格 换行", paragraphs[0]["text"])

    def test_latin_lines_still_join_with_a_space(self):
        lines = [
            _line("the paragraph continues on", 54, 210, 200, size=10),
            _line("the following line as usual", 54, 226, 200, size=10),
        ]
        paragraphs = paragraphize(lines)
        self.assertIn("on the following", paragraphs[0]["text"])

    def test_chinese_abstract_is_collected(self):
        parsed = self.parse("chinese_two_column")
        self.assertIsNotNone(parsed["abstract"])
        self.assertIn("结构化解析方法", parsed["abstract"]["text"])

    def test_chinese_references_are_collected(self):
        parsed = self.parse("chinese_two_column")
        self.assertGreaterEqual(len(parsed["references"]), 1)
        self.assertIn("文献解析方法", parsed["references"][0]["text"])
        self.assertEqual(parsed["references"][0]["label"], "1")

    def test_chinese_numbered_headings_are_recognised(self):
        parsed = self.parse("chinese_two_column")
        titles = [heading["title"] for heading in parsed["outline"]]
        self.assertIn("摘要", titles)
        self.assertIn("参考文献", titles)
        numbered = [heading["number"] for heading in parsed["outline"] if heading["number"]]
        self.assertEqual(numbered, ["1", "2"])


class TableTest(CorpusMixin):
    def test_merged_cells_are_preserved(self):
        parsed = self.parse("table_merged")
        table = parsed["tables"][0]
        self.assertEqual(table["n_cols"], 4)
        self.assertEqual(table["n_rows"], 5)
        self.assertGreaterEqual(table["header_rows"], 1)
        self.assertIn("<table>", table["html"])
        self.assertIn("|", table["markdown"])

    def test_cross_page_table_joins_and_drops_the_repeated_header(self):
        parsed = self.parse("table_paged")
        self.assertEqual(len(parsed["tables"]), 1, "the continuation was not joined")
        table = parsed["tables"][0]
        self.assertEqual(table["n_rows"], 6)
        header_count = sum(1 for row in table["rows"]
                           if [c.get("text") for c in row][:1] == ["Benchmark"])
        self.assertEqual(header_count, 1, "the repeated header was kept")

    def test_unrelated_tables_are_not_joined(self):
        """Two tables with different first rows must stay separate."""
        from pdfstruct.tables import merge_cross_page
        first = {"page": 1, "n_cols": 2, "col_boundaries": [0, 100, 200],
                 "header_rows": 1, "confidence": 0.9,
                 "rows": [[{"text": "Name"}, {"text": "Value"}], [{"text": "a"}, {"text": "1"}]],
                 "bbox": [0, 500, 200, 560]}
        second = {"page": 2, "n_cols": 2, "col_boundaries": [0, 100, 200],
                  "header_rows": 1, "bbox": [0, 60, 200, 120],
                  "rows": [[{"text": "Region"}, {"text": "Total"}], [{"text": "x"}, {"text": "2"}]]}
        merged = merge_cross_page([first, second])
        self.assertEqual(len(merged), 2)

    def test_table_rows_are_rectangular(self):
        for name in ("table_merged", "table_paged"):
            for table in self.parse(name)["tables"]:
                for row in table["rows"]:
                    self.assertEqual(len(row), table["n_cols"])


class SectionTest(unittest.TestCase):
    def _paragraph(self, text, size, page=1):
        return {"text": text, "page": page, "bbox": [0, 0, 100, size],
                "size": size, "bold": False, "italic": False, "lines": [],
                "column": 0, "indent_pt": 0.0, "spaces_inserted": 0,
                "block_ids": [], "pages": [page]}

    def test_numbered_heading_depth_follows_the_number_not_the_size(self):
        paragraphs = [
            self._paragraph("1 Introduction", 14),
            self._paragraph("body text " * 40, 10),
            self._paragraph("1.1 Setup", 12),
            self._paragraph("body text " * 40, 10),
        ]
        result, _ = detect_sections(paragraphs)
        levels = [p["level"] for p in result if p["role"] == "heading"]
        self.assertEqual(levels, [1, 2])

    def test_unnumbered_heading_does_not_inherit_a_numbered_heading_size(self):
        paragraphs = [
            self._paragraph("1 Method", 12),
            self._paragraph("body text " * 40, 10),
            self._paragraph("Acknowledgments", 12),
            self._paragraph("body text " * 40, 10),
        ]
        result, _ = detect_sections(paragraphs)
        headings = [(p["text"], p["level"]) for p in result if p["role"] == "heading"]
        self.assertIn(("Acknowledgments", 1), headings,
                      "named sections must be level 1 regardless of font size")


class ContractTest(CorpusMixin):
    def test_unknown_field_is_null_and_declared(self):
        parsed = self.parse("two_column")
        result = build_result(parsed, {"output_contract": ["nonsense_field"]},
                              case_id="t", input_path=self.paths["two_column"])
        self.assertIsNone(result["fields"]["nonsense_field"])
        self.assertEqual(result["unresolved"][0]["field"], "nonsense_field")

    def test_fuzzy_alias_rejects_a_loose_match(self):
        self.assertEqual(resolve_field("tables"), "tables")
        self.assertEqual(resolve_field("table_rows"), "tables")
        self.assertIsNone(resolve_field("author_year"),
                          "a half-matching name must not resolve silently")

    def test_status_never_claims_success_with_low_recall(self):
        parsed = self.parse("two_column")
        parsed["quality"]["char_recall"] = 0.5
        result = build_result(parsed, {"output_contract": []}, case_id="t")
        self.assertNotEqual(result["status"], "success")

    def test_bboxes_and_pages_are_in_range(self):
        parsed = self.parse("two_column")
        pages = parsed["document"]["pages"]
        for block in parsed["blocks"]:
            self.assertTrue(1 <= block["page"] <= pages)
            x0, y0, x1, y1 = block["bbox"]
            self.assertLessEqual(x0, x1)
            self.assertLessEqual(y0, y1)


class ExternalToolTest(CorpusMixin):
    """The declared `pdf-text-tool` / `pdftotext` fallback, with a fake binary."""

    def _install_fake(self, tmpdir, name, body):
        directory = os.path.join(tmpdir, "fakebin")
        os.makedirs(directory, exist_ok=True)
        if os.name == "nt":
            path = os.path.join(directory, name + ".cmd")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("@echo off\n" + body + "\n")
        else:
            path = os.path.join(directory, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\n" + body + "\n")
            os.chmod(path, 0o755)
        return directory

    def test_no_tool_returns_nothing(self):
        from pdfstruct import external
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = self.tmp
        try:
            texts, engine = external.page_texts(self.paths["two_column"], [1])
        finally:
            os.environ["PATH"] = saved
        self.assertEqual(texts, {})
        self.assertIsNone(engine)

    def test_fake_text_tool_supplies_a_page(self):
        from pdfstruct import external
        directory = self._install_fake(self.tmp, "pdftotext", "echo recovered text")
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = directory + os.pathsep + saved
        try:
            texts, engine = external.page_texts(self.paths["two_column"], [1])
        finally:
            os.environ["PATH"] = saved
        self.assertEqual(engine, "pdftotext")
        self.assertIn("recovered text", texts.get(1, ""))


class RobustnessTest(CorpusMixin):
    def test_truncated_pdf_raises_pdf_error(self):
        with self.assertRaises(PdfError):
            open_pdf(self.paths["truncated"])

    def test_missing_pdf_reports_instead_of_crashing(self):
        from scripts.parse_pdf import main  # type: ignore
        empty = tempfile.mkdtemp(prefix="pdfstruct-empty-")
        out = os.path.join(empty, "none.json")
        code = main(["--input", os.path.join(self.tmp, "nope.pdf"),
                     "--out", out, "--quiet"])
        self.assertNotEqual(code, 0)
        with open(out, encoding="utf-8") as handle:
            result = json.load(handle)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["error"])

    def test_alternate_backend_is_optional_and_agrees_if_present(self):
        """PyMuPDF is optional. When installed it must produce a comparable parse."""
        try:
            import fitz  # noqa: F401
        except ImportError:
            self.skipTest("PyMuPDF not installed; the built-in backend is the only one")
        from pdfstruct.engine import open_pdf as opener
        builtin = parse_document(opener(self.paths["two_column"], prefer="builtin"))
        alternate = parse_document(opener(self.paths["two_column"], prefer="pymupdf"))
        self.assertEqual(builtin["document"]["pages"], alternate["document"]["pages"])
        self.assertGreater(alternate["quality"]["char_recall"], 0.8)

    def test_truncated_file_is_flagged_even_when_it_still_parses(self):
        """Losing the trailer is not a crash; it is a fact to report."""
        source = self.paths["two_column"]
        with open(source, "rb") as handle:
            data = handle.read()
        cut = data[: -12]  # drop the %%EOF marker, keep every object
        path = os.path.join(self.tmp, "no-eof.pdf")
        with open(path, "wb") as handle:
            handle.write(cut)
        document = open_pdf(path)
        self.assertTrue(document.truncated)
        parsed = parse_document(document)
        codes = [entry.get("code") for entry in parsed["diagnostics"]]
        self.assertIn("truncated_file", codes)

    def test_parsing_is_not_pathologically_slow(self):
        """A floor, not a benchmark: catches a change that makes parsing unusable."""
        import time
        started = time.perf_counter()
        document = open_pdf(self.paths["two_column"])
        parse_document(document)
        elapsed = time.perf_counter() - started
        pages_per_second = document.page_count / max(elapsed, 1e-6)
        self.assertGreater(pages_per_second, 2.0,
                           f"parsed at {pages_per_second:.1f} pages/s: {elapsed:.2f}s for "
                           f"{document.page_count} pages")

    def test_random_byte_corruption_does_not_hang_or_crash_oddly(self):
        """Mutating bytes must yield PdfError, never a random exception type."""
        with open(self.paths["equations"], "rb") as handle:
            source = handle.read()
        rng = random.Random(1234)
        for _ in range(12):
            data = bytearray(source)
            for _ in range(20):
                index = rng.randrange(len(data))
                data[index] = rng.randrange(256)
            path = os.path.join(self.tmp, "fuzz.pdf")
            with open(path, "wb") as handle:
                handle.write(bytes(data))
            try:
                parsed = parse_document(open_pdf(path))
            except PdfError:
                continue
            except Exception as exc:  # noqa: BLE001 - the point of the test
                self.fail(f"unexpected {type(exc).__name__} on corrupted input: {exc}")
            self.assertIn("blocks", parsed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
