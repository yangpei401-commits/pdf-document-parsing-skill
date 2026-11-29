"""Tests for the OCR adapter plumbing, independent of any real OCR engine.

The engine is third-party and may be absent; the code under test is the part this
skill owns — decoding the embedded image, calling an engine, mapping pixel boxes
back into PDF points, and turning the result into anchored blocks with the right
status. So these tests stub the engine and check the wiring around it.

Run: python3 -m pytest tests/test_ocr_adapter.py -q
  or: python3 -m unittest tests.test_ocr_adapter -v
"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)

from pdfstruct import ocr                        # noqa: E402
from pdfstruct.contract import build_result      # noqa: E402
from pdfstruct.engine import open_pdf            # noqa: E402
from pdfstruct.pipeline import parse_document    # noqa: E402


def _build_scanned(tmpdir: str) -> str:
    import make_corpus
    path = os.path.join(tmpdir, "scanned.pdf")
    make_corpus.scanned(path)
    return path


class OcrAdapterTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="pdfstruct-ocr-")
        self.pdf = _build_scanned(self.tmp)

    def test_image_is_extractable_without_a_renderer(self):
        document = open_pdf(self.pdf)
        page = document.pages[0]
        self.assertTrue(page.images, "the fixture should carry one full-page image")
        image = ocr.image_to_pil(page.images[0])
        self.assertIsNotNone(image, "the embedded JPEG should decode with Pillow")
        self.assertGreater(image.width, 100)

    def test_no_engine_reports_rather_than_fabricates(self):
        document = open_pdf(self.pdf)
        parsed = parse_document(document)
        codes = [entry["code"] for entry in parsed["diagnostics"]]
        if ocr.available_engines():
            self.assertIn("ocr_used", codes)
        else:
            self.assertIn("ocr_unavailable", codes)
            self.assertIsNone(parsed["quality"]["char_recall"])
            self.assertEqual(parsed["quality"]["native_chars"], 0)

    def test_stubbed_engine_produces_anchored_blocks(self):
        original_engines = ocr.available_engines
        original_rapid = ocr._ocr_rapidocr

        def fake_engines():
            return ["rapidocr"]

        def fake_rapid(image):
            # Two lines, in the pixel space of the decoded image.
            width, height = image.width, image.height
            return ocr.OcrResult("rapidocr", [
                ocr.OcrLine("Scanned Sample Optical Character Recognition",
                            (100, 100, width - 100, 160), 0.9),
                ocr.OcrLine("Every glyph is pixels inside one embedded image",
                            (100, 180, width - 100, 220), 0.8),
            ])

        ocr.available_engines = fake_engines
        ocr._ocr_rapidocr = fake_rapid
        try:
            document = open_pdf(self.pdf)
            parsed = parse_document(document)
        finally:
            ocr.available_engines = original_engines
            ocr._ocr_rapidocr = original_rapid

        codes = [entry["code"] for entry in parsed["diagnostics"]]
        self.assertIn("ocr_used", codes)
        ocr_blocks = [b for b in parsed["blocks"] if b.get("source") == "ocr"]
        self.assertEqual(len(ocr_blocks), 2)
        for block in ocr_blocks:
            # PDF-point anchors, not pixel coordinates.
            x0, y0, x1, y1 = block["bbox"]
            self.assertGreaterEqual(x0, -1)
            self.assertGreaterEqual(y0, -1)
            self.assertLessEqual(x1, 613)
            self.assertLessEqual(y1, 793)
            self.assertGreater(x1, x0)
            self.assertEqual(block["page"], 1)
        self.assertIn("Scanned Sample", parsed["text"])

        result = build_result(parsed, {"output_contract": ["full_text"]},
                              case_id="stub", input_path=self.pdf)
        self.assertEqual(result["status"], "partial",
                         "OCR-derived text is a partial parse, not a success")
        self.assertTrue(any("OCR" in note for note in result["uncertainty"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
