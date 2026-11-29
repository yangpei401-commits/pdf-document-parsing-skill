"""Exercise the OCR backends that a real environment might provide.

Only the Tesseract CLI has actually run in this project; the platform `ocr-tool`
branch and the two Python backends are code written for environments this machine
does not have. A code path that has never executed is not a feature, so these tests
drive them with simulated engines and check what the adapter does with each answer -
including the case where an engine returns text but no coordinates.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from pdfstruct import ocr  # noqa: E402


TSV = """level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext
5\t1\t1\t1\t1\t1\t100\t50\t80\t18\t96.0\tScanned
5\t1\t1\t1\t1\t2\t190\t50\t60\t18\t92.0\tSample
5\t1\t1\t1\t2\t1\t100\t90\t120\t18\t88.0\tsecond
5\t1\t1\t1\t2\t2\t230\t90\t40\t18\t90.0\tline
"""


class TesseractParsingTest(unittest.TestCase):
    def test_tsv_output_is_grouped_into_lines(self):
        result = ocr._lines_from_tesseract_tsv(TSV, "tesseract")
        self.assertIsNotNone(result)
        self.assertEqual(result.engine, "tesseract")
        self.assertEqual([line.text for line in result.lines],
                         ["Scanned Sample", "second line"])
        first = result.lines[0]
        self.assertEqual(first.bbox, (100, 50, 250, 68))
        self.assertAlmostEqual(result.mean_confidence, 0.915, places=3)

    def test_tsv_without_words_is_none(self):
        self.assertIsNone(ocr._lines_from_tesseract_tsv(TSV.splitlines()[0], "tesseract"))

    def test_pytesseract_dict_is_grouped_into_lines(self):
        data = {
            "text": ["Scanned", "Sample", "", "second", "line"],
            "conf": [96.0, 92.0, -1, 88.0, 90.0],
            "left": [100, 190, 0, 100, 230],
            "top": [50, 50, 0, 90, 90],
            "width": [80, 60, 0, 120, 40],
            "height": [18, 18, 0, 18, 18],
            "block_num": [1, 1, 1, 1, 1],
            "par_num": [1, 1, 1, 1, 1],
            "line_num": [1, 1, 1, 2, 2],
        }
        result = ocr._lines_from_tesseract_dict(data, "pytesseract")
        self.assertIsNotNone(result)
        self.assertEqual([line.text for line in result.lines],
                         ["Scanned Sample", "second line"])


class PlatformToolTest(unittest.TestCase):
    """The `ocr-tool` branch: text on stdout, no geometry, unknown CLI shape."""

    def setUp(self):
        self.fake_result = mock.Mock(returncode=0, stdout="line one\nline two\n", stderr="")

    def test_platform_cli_text_is_accepted_without_geometry(self):
        with mock.patch.object(ocr.shutil, "which", side_effect=lambda name: "/usr/bin/ocr-tool"
                               if name == "ocr-tool" else None), \
                mock.patch.object(ocr.subprocess, "run", return_value=self.fake_result), \
                mock.patch.object(ocr, "image_to_pil", return_value=_TinyImage()), \
                mock.patch.object(ocr, "_page_images", return_value=[_TinyImage()]):
            result = ocr._ocr_platform_cli(_TinyImage())
        self.assertIsNotNone(result)
        parsed, name = result
        self.assertEqual(name, "ocr-tool")
        self.assertEqual([line.text for line in parsed.lines], ["line one", "line two"])
        for line in parsed.lines:
            self.assertEqual(line.bbox, (0.0, 0.0, 0.0, 0.0))

    def test_failed_command_yields_none(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="boom")
        with mock.patch.object(ocr.shutil, "which", side_effect=lambda name: "/usr/bin/ocr-tool"
                               if name == "ocr-tool" else None), \
                mock.patch.object(ocr.subprocess, "run", return_value=failed), \
                mock.patch("tempfile.mkstemp", return_value=(0, os.devnull)):
            self.assertIsNone(ocr._ocr_platform_cli(_TinyImage()))

    def test_no_engine_found(self):
        with mock.patch.object(ocr.shutil, "which", return_value=None):
            self.assertIsNone(ocr._ocr_platform_cli(_TinyImage()))


class WindowsShellTest(unittest.TestCase):
    def test_cmd_shim_is_run_through_the_shell_on_windows(self):
        argv = ocr._argv_for("C:\\tools\\ocr-tool.cmd", ["--input", "a.png"])
        if os.name == "nt":
            self.assertEqual(argv[:3], ["cmd", "/c", "C:\\tools\\ocr-tool.cmd"])
        else:
            self.assertEqual(argv, ["C:\\tools\\ocr-tool.cmd", "--input", "a.png"])


class AvailableEnginesTest(unittest.TestCase):
    def test_engine_probe_reports_a_list(self):
        engines = ocr.available_engines()
        self.assertIsInstance(engines, list)
        # Every reported engine must be one the adapter can actually dispatch.
        known = {"rapidocr", "pytesseract", "tesseract", "ocr-tool", "ocr"}
        self.assertTrue(set(engines) <= known, engines)


class _TinyImage:
    width = 10
    height = 10
    info: dict = {}

    def save(self, path):
        with open(path, "wb") as handle:
            handle.write(b"\x89PNG")

    def convert(self, mode):
        return self


if __name__ == "__main__":
    unittest.main(verbosity=2)
