"""OCR fallback for pages that carry no text layer.

A scanned page is an image XObject, so there is no need to rasterise the PDF to
read it: the embedded image can be decoded directly (JPEG passes through, Flate
becomes raw pixels) and handed to whatever OCR exists. That matters because this
package has no renderer of its own.

Engines are tried in this order, and whichever answers is recorded in the result:

1. ``rapidocr`` — ``rapidocr-onnxruntime``, self-contained (models ship in the wheel)
2. ``pytesseract`` — needs the ``tesseract`` binary as well
3. ``tesseract`` — the CLI, parsing its TSV output for line boxes
4. ``ocr-tool`` / ``ocr`` — a platform-provided CLI, invoked best-effort

Everything here is optional. When no engine is present the caller reports that
condition rather than returning empty text that looks like a valid parse.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile

MIN_IMAGE_AREA_FRACTION = 0.12
MAX_PIXELS = 30_000_000


class OcrLine:
    __slots__ = ("text", "bbox", "confidence")

    def __init__(self, text: str, bbox, confidence: float):
        self.text = text
        self.bbox = bbox
        self.confidence = confidence

    def as_dict(self) -> dict:
        return {"text": self.text,
                "bbox": [round(v, 1) for v in self.bbox],
                "confidence": round(self.confidence, 3)}


class OcrResult:
    def __init__(self, engine: str, lines: list[OcrLine]):
        self.engine = engine
        self.lines = lines
        self.downscaled = False
        self.page_box = None

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines if line.text.strip())

    @property
    def mean_confidence(self) -> float:
        confidences = [line.confidence for line in self.lines if line.text.strip()]
        return sum(confidences) / len(confidences) if confidences else 0.0


# --------------------------------------------------------------------------
# engine discovery
# --------------------------------------------------------------------------

def available_engines() -> list[str]:
    """Which OCR backends this machine can actually run, in preference order."""
    engines = []
    try:
        from rapidocr_onnxruntime import RapidOCR  # noqa: F401
        engines.append("rapidocr")
    except Exception:
        pass
    try:
        import pytesseract
        if shutil.which("tesseract"):
            engines.append("pytesseract")
    except Exception:
        pass
    if shutil.which("tesseract"):
        engines.append("tesseract")
    for name in ("ocr-tool", "ocr"):
        if shutil.which(name):
            engines.append(name)
            break
    return engines


# --------------------------------------------------------------------------
# image decoding
# --------------------------------------------------------------------------

def image_to_pil(image_box):
    """Decode an embedded image XObject to a PIL image, or None."""
    try:
        from PIL import Image
    except ImportError:
        return None
    stream = getattr(image_box, "stream", None)
    if stream is None:
        return None
    try:
        data = stream.decode()
    except Exception:
        return None
    if not data:
        return None
    if data[:2] == b"\xff\xd8":                      # JPEG
        image = Image.open(io.BytesIO(data))
        image.load()
        return _bounded(image)
    if data[:8] == b"\x89PNG\r\n\x1a\n":             # PNG
        image = Image.open(io.BytesIO(data))
        image.load()
        return _bounded(image)
    # Otherwise the filter chain was identity within our decoder: raw pixels.
    doc = getattr(stream, "_doc", None)
    dic = stream.dic
    resolve = doc.resolve if doc is not None else (lambda value: value)
    width = resolve(dic.get("Width"))
    height = resolve(dic.get("Height"))
    if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
        return None
    bpc = resolve(dic.get("BitsPerComponent")) or 8
    colour = str(resolve(dic.get("ColorSpace")) or "")
    if bpc != 8 or len(data) < width * height:
        return None
    if colour in ("DeviceRGB", "RGB", "/DeviceRGB") and len(data) >= width * height * 3:
        return Image.frombytes("RGB", (width, height), data[: width * height * 3])
    if colour in ("DeviceGray", "G", "/DeviceGray") and len(data) >= width * height:
        return Image.frombytes("L", (width, height), data[: width * height])
    return None


def _bounded(image):
    """Keep OCR tractable on very large scans, recording that it happened."""
    if image.width * image.height <= MAX_PIXELS:
        return image
    ratio = (MAX_PIXELS / (image.width * image.height)) ** 0.5
    scaled = image.resize((max(1, int(image.width * ratio)),
                           max(1, int(image.height * ratio))))
    scaled.info["pdfstruct_downscaled"] = True
    return scaled


def _argv_for(binary: str, args: list[str]) -> list[str]:
    """Wrap .cmd/.bat shims so they can be executed on Windows."""
    if os.name == "nt" and binary.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", binary, *args]
    return [binary, *args]


def _page_images(page):
    """Images large enough to be page content rather than decoration."""
    boxes = page.images if hasattr(page, "images") else []
    chosen = []
    for image in boxes:
        image_area = max(0.0, (image.x1 - image.x0) * (image.y1 - image.y0))
        if image_area < 10_000:
            continue
        chosen.append((image_area, image))
    if not chosen:
        return []
    largest = max(area for area, _ in chosen)
    return [image for image_area, image in chosen
            if image_area >= max(MIN_IMAGE_AREA_FRACTION * largest, 10_000)]


# --------------------------------------------------------------------------
# engines
# --------------------------------------------------------------------------

def _ocr_rapidocr(image) -> OcrResult | None:
    try:
        import numpy as np
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        return None
    try:
        engine = _RAPIDOCR or RapidOCR()
    except Exception:
        return None
    globals()["_RAPIDOCR"] = engine
    try:
        result, _ = engine(np.array(image.convert("RGB")))
    except Exception:
        return None
    lines = []
    for item in result or []:
        try:
            box, text, score = item[0], item[1], float(item[2])
        except (IndexError, TypeError, ValueError):
            continue
        xs = [point[0] for point in box]
        ys = [point[1] for point in box]
        lines.append(OcrLine(str(text).strip(), (min(xs), min(ys), max(xs), max(ys)), score))
    return OcrResult("rapidocr", lines) if lines else None


_RAPIDOCR = None


def _ocr_pytesseract(image) -> OcrResult | None:
    try:
        import pytesseract
        from pytesseract import Output
    except Exception:
        return None
    try:
        data = pytesseract.image_to_data(image, output_type=Output.DICT)
    except Exception:
        return None
    return _lines_from_tesseract_dict(data, "pytesseract")


def _lines_from_tesseract_dict(data, engine: str) -> OcrResult | None:
    buckets: dict[tuple, list] = {}
    count = len(data.get("text", []))
    for index in range(count):
        word = (data["text"][index] or "").strip()
        if not word:
            continue
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError):
            confidence = -1.0
        if confidence < 0:
            continue
        key = (data.get("block_num", [0] * count)[index],
               data.get("par_num", [0] * count)[index],
               data.get("line_num", [0] * count)[index])
        left = data["left"][index]
        top = data["top"][index]
        width = data["width"][index]
        height = data["height"][index]
        buckets.setdefault(key, []).append((word, left, top, width, height, confidence))
    lines = []
    for key in sorted(buckets):
        words = sorted(buckets[key], key=lambda item: item[1])
        text = " ".join(word for word, *_ in words)
        x0 = min(item[1] for item in words)
        y0 = min(item[2] for item in words)
        x1 = max(item[1] + item[3] for item in words)
        y1 = max(item[2] + item[4] for item in words)
        confidence = sum(item[5] for item in words) / len(words) / 100.0
        lines.append(OcrLine(text, (x0, y0, x1, y1), confidence))
    return OcrResult(engine, lines) if lines else None


def _ocr_tesseract_cli(image) -> OcrResult | None:
    binary = shutil.which("tesseract")
    if not binary:
        return None
    handle, path = tempfile.mkstemp(suffix=".png")
    os.close(handle)
    try:
        image.save(path)
        completed = subprocess.run(_argv_for(binary, [path, "-", "tsv"]),
                                   capture_output=True, text=True, timeout=120)
        if completed.returncode != 0:
            return None
        return _lines_from_tesseract_tsv(completed.stdout, "tesseract")
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _lines_from_tesseract_tsv(text: str, engine: str) -> OcrResult | None:
    header = None
    buckets: dict[tuple, list] = {}
    for row in text.splitlines():
        fields = row.split("\t")
        if header is None:
            header = fields
            continue
        if len(fields) != len(header):
            continue
        record = dict(zip(header, fields))
        word = (record.get("text") or "").strip()
        if not word:
            continue
        try:
            confidence = float(record.get("conf", -1))
        except ValueError:
            continue
        if confidence < 0:
            continue
        key = (record.get("block_num"), record.get("par_num"), record.get("line_num"))
        try:
            buckets.setdefault(key, []).append((
                word, int(record["left"]), int(record["top"]),
                int(record["width"]), int(record["height"]), confidence,
            ))
        except (KeyError, ValueError):
            continue
    lines = []
    for key in sorted(buckets, key=lambda k: tuple(str(part) for part in k)):
        words = sorted(buckets[key], key=lambda item: item[1])
        lines.append(OcrLine(
            " ".join(word for word, *_ in words),
            (min(item[1] for item in words), min(item[2] for item in words),
             max(item[1] + item[3] for item in words),
             max(item[2] + item[4] for item in words)),
            sum(item[5] for item in words) / len(words) / 100.0,
        ))
    return OcrResult(engine, lines) if lines else None


def _ocr_platform_cli(image) -> tuple[OcrResult | None, str] | None:
    for name in ("ocr-tool", "ocr"):
        binary = shutil.which(name)
        if not binary:
            continue
        handle, path = tempfile.mkstemp(suffix=".png")
        os.close(handle)
        try:
            image.save(path)
            for argv in (_argv_for(binary, [path]),
                         _argv_for(binary, ["--input", path]),
                         _argv_for(binary, ["-i", path])):
                try:
                    completed = subprocess.run(argv, capture_output=True, text=True, timeout=120)
                except (OSError, subprocess.SubprocessError):
                    continue
                if completed.returncode == 0 and completed.stdout.strip():
                    lines = [
                        OcrLine(line.strip(), (0.0, 0.0, 0.0, 0.0), 0.5)
                        for line in completed.stdout.splitlines() if line.strip()
                    ]
                    if lines:
                        return OcrResult(name, lines), name
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
    return None


# --------------------------------------------------------------------------
# public entry point
# --------------------------------------------------------------------------

def ocr_page(page) -> OcrResult | None:
    """OCR the page-sized images of ``page`` and map boxes into PDF points."""
    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        return None
    images = _page_images(page)
    if not images:
        return None
    engines = available_engines()
    if not engines:
        return None
    for image_box in images[:2]:  # page images, not every decoration
        image = image_to_pil(image_box)
        if image is None:
            continue
        result = None
        for engine in engines:
            if engine == "rapidocr":
                result = _ocr_rapidocr(image)
            elif engine == "pytesseract":
                result = _ocr_pytesseract(image)
            elif engine == "tesseract":
                result = _ocr_tesseract_cli(image)
            else:
                outcome = _ocr_platform_cli(image)
                result = outcome[0] if outcome else None
            if result is not None and result.lines:
                break
            result = None
        if result is None:
            continue
        result.downscaled = bool(image.info.get("pdfstruct_downscaled"))
        result.page_box = (image_box.x0, image_box.y0, image_box.x1, image_box.y1)
        _map_boxes(result, image_box, image)
        return result
    return None


def _map_boxes(result: OcrResult, image_box, image) -> None:
    """Pixel boxes -> PDF points inside the image's page rectangle."""
    width = max(1, image.width)
    height = max(1, image.height)
    span_x = (image_box.x1 - image_box.x0) / width
    span_y = (image_box.y1 - image_box.y0) / height
    for line in result.lines:
        x0, y0, x1, y1 = line.bbox
        if x1 <= x0 or y1 <= y0:
            # The engine returned text but no geometry (a CLI that prints only
            # stdout). Leave the anchor unset so the caller can mark it as
            # synthetic rather than pretend the whole page is that line.
            line.bbox = None
            continue
        line.bbox = (image_box.x0 + x0 * span_x, image_box.y0 + y0 * span_y,
                     image_box.x0 + x1 * span_x, image_box.y0 + y1 * span_y)
