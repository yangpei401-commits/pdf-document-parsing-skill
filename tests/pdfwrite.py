"""A minimal PDF writer, used only to build test documents with known layout.

Writing the fixture PDFs directly (instead of with a PDF library) keeps the test
corpus dependency-free and makes the ground truth exact: the generator decides
which glyph goes where, so the expected reading order is known rather than
inferred from a rendered page.
"""

from __future__ import annotations

import zlib

FONTS = {
    "F1": ("Helvetica", "WinAnsiEncoding"),
    "F2": ("Helvetica-Bold", "WinAnsiEncoding"),
    "F3": ("Times-Roman", "WinAnsiEncoding"),
    "F4": ("Times-Italic", "WinAnsiEncoding"),
    "F5": ("Courier", "WinAnsiEncoding"),
}

# Approximate advance widths (per 1000 units) for the base-14 fonts we use.
_HELV = {" ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667,
         "'": 191, "(": 333, ")": 333, "*": 389, "+": 584, ",": 278, "-": 333,
         ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584,
         "?": 556, "@": 1015, "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556,
         "`": 333, "{": 334, "|": 260, "}": 334, "~": 584}
for _digit in "0123456789":
    _HELV[_digit] = 556
for _char in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _HELV[_char] = 667
for _char in "abcdefghijklmnopqrstuvwxyz":
    _HELV[_char] = 556


_TIMES = {
    " ": 250, "!": 333, '"': 408, "#": 500, "$": 500, "%": 833, "&": 778,
    "'": 333, "(": 333, ")": 333, "*": 500, "+": 564, ",": 250, "-": 333,
    ".": 250, "/": 278, ":": 278, ";": 278, "<": 564, "=": 564, ">": 564,
    "?": 444, "@": 921, "[": 333, "]": 333, "^": 469, "_": 500,
    "`": 333, "{": 480, "|": 200, "}": 480, "~": 541,
}
for _d in "0123456789":
    _TIMES[_d] = 500
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _TIMES[_c] = 667
for _c, _w in {"A": 722, "B": 667, "C": 667, "D": 722, "E": 611, "F": 556,
               "G": 722, "H": 722, "I": 333, "J": 389, "K": 722, "L": 611,
               "M": 889, "N": 722, "O": 722, "P": 556, "Q": 722, "R": 667,
               "S": 556, "T": 611, "U": 722, "V": 722, "W": 944, "X": 722,
               "Y": 722, "Z": 611}.items():
    _TIMES[_c] = _w
for _c, _w in {"a": 444, "b": 500, "c": 444, "d": 500, "e": 444, "f": 333,
               "g": 500, "h": 500, "i": 278, "j": 278, "k": 500, "l": 278,
               "m": 778, "n": 500, "o": 500, "p": 500, "q": 500, "r": 333,
               "s": 389, "t": 278, "u": 500, "v": 500, "w": 722, "x": 500,
               "y": 500, "z": 444}.items():
    _TIMES[_c] = _w


def text_width(text: str, size: float, font: str = "F1") -> float:
    """Advance width in the actual font, so the fixtures' ground truth is
    measured rather than approximated with Helvetica metrics."""
    if font == "F5":
        return len(text) * size * 0.6
    table = _TIMES if font in ("F3", "F4") else _HELV
    return sum(table.get(char, 500 if table is _TIMES else 556)
               for char in text) / 1000.0 * size


def _escape(text: str) -> bytes:
    out = []
    for char in text:
        code = ord(char)
        if char in "()\\":
            out.append("\\" + char)
        elif 32 <= code < 127:
            out.append(char)
        elif code < 256:
            out.append("\\%03o" % code)
        else:
            out.append("?")
    return "".join(out).encode("latin-1")


def font_widths(font: str) -> list[int]:
    """Per-character advances for codes 32..255, as a real font would declare."""
    if font == "F5":
        return [600] * 224
    table = _TIMES if font in ("F3", "F4") else _HELV
    default = 500 if table is _TIMES else 556
    return [int(round(table.get(chr(code), default) / 1000.0 * 1000))
            for code in range(32, 256)]


class Page:
    def __init__(self, width: float, height: float):
        self.width = width
        self.height = height
        self.parts: list[bytes] = []
        self.cjk_codes: set[int] = set()
        self.cjk_width: float = 10.0

    def text_cjk(self, x: float, y: float, text: str, size: float = 10) -> None:
        """Draw CJK text through a Type0 font (Identity-H, 1 em per glyph)."""
        baseline = self.height - y - size * 0.8
        codes = "".join(f"{ord(char):04X}" for char in text if char.strip())
        self.parts.append(
            (f"BT 0 0 0 rg /F0 {size} Tf 1 0 0 1 {x:.2f} {baseline:.2f} Tm "
             f"<{codes}> Tj ET").encode("latin-1"))
        self.cjk_codes.update(ord(char) for char in text if char.strip())
        self.cjk_width = size

    def text(self, x: float, y: float, text: str, size: float = 10,
             font: str = "F1", color: tuple[float, float, float] = (0, 0, 0)) -> None:
        """Draw text with (x, y) as the top-left corner in a y-down page space."""
        baseline = self.height - y - size * 0.8
        r, g, b = color
        head = (f"BT {r:.3f} {g:.3f} {b:.3f} rg /{font} {size} Tf "
                f"1 0 0 1 {x:.2f} {baseline:.2f} Tm (").encode("latin-1")
        self.parts.append(head + _escape(text) + b") Tj ET")

    def line(self, x0: float, y0: float, x1: float, y1: float, width: float = 0.6) -> None:
        self.parts.append(
            f"{width} w 0 0 0 RG {x0:.2f} {self.height - y0:.2f} m "
            f"{x1:.2f} {self.height - y1:.2f} l S".encode("latin-1")
        )

    def rect(self, x: float, y: float, w: float, h: float,
             fill: tuple[float, float, float] | None = None) -> None:
        base = f"{x:.2f} {self.height - y - h:.2f} {w:.2f} {h:.2f} re"
        if fill:
            r, g, b = fill
            self.parts.append(f"{r:.3f} {g:.3f} {b:.3f} rg {base} f".encode("latin-1"))
        else:
            self.parts.append(f"{base} S".encode("latin-1"))

    def image(self, x: float, y: float, w: float, h: float, name: str = "Im1") -> None:
        self.parts.append(
            f"q {w:.2f} 0 0 {h:.2f} {x:.2f} {self.height - y - h:.2f} cm /{name} Do Q"
            .encode("latin-1")
        )


class PdfWriter:
    def __init__(self):
        self.pages: list[Page] = []
        self.images: list[dict] = []

    @property
    def cjk_codes(self) -> set[int]:
        codes: set[int] = set()
        for page in self.pages:
            codes |= page.cjk_codes
        return codes

    def add_page(self, width: float = 612, height: float = 792) -> Page:
        page = Page(width, height)
        self.pages.append(page)
        return page

    def add_image(self, jpeg_bytes: bytes, width: int, height: int) -> str:
        name = f"Im{len(self.images) + 1}"
        self.images.append({"name": name, "data": jpeg_bytes,
                            "width": width, "height": height})
        return name

    def save(self, path: str) -> None:
        objects: list[bytes] = []

        def add(payload: bytes) -> int:
            objects.append(payload)
            return len(objects)

        catalog_id = add(b"<< /Type /Catalog /Pages 2 0 R >>")
        pages_id = add(b"")  # filled in later
        font_ids = {}
        for key, (base, encoding) in FONTS.items():
            widths = " ".join(str(w) for w in font_widths(key))
            font_ids[key] = add(
                (f"<< /Type /Font /Subtype /Type1 /BaseFont /{base} "
                 f"/Encoding /{encoding} /FirstChar 32 /LastChar 255 "
                 f"/Widths [{widths}] >>").encode("latin-1")
            )
        # A Type0 font for CJK: Identity-H encoding, one em per glyph, and a
        # ToUnicode map that is the identity - enough for a parser to read the
        # text without shipping a real font file.
        cjk_codes = sorted(self.cjk_codes)
        if cjk_codes:
            entries = [f"<{code:04X}> <{code:04X}>" for code in cjk_codes]
            blocks = [entries[i:i + 100] for i in range(0, len(entries), 100)]
            cmap = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
                    "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
                    "/CMapName /Adobe-Identity-UCS def", "/CMapType 2 def",
                    "1 begincodespacerange", "<0000> <FFFF>", "endcodespacerange"]
            for block in blocks:
                cmap.append(f"{len(block)} beginbfchar")
                cmap.extend(block)
                cmap.append("endbfchar")
            cmap += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
            payload = "\n".join(cmap).encode("latin-1")
            cmap_id = add(
                (f"<< /Length {len(payload)} >>\nstream\n").encode("latin-1")
                + payload + b"\nendstream"
            )
            cid_id = add(
                b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /TestCJK "
                b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
                b"/DW 1000 /W [0 65535 1000] >>"
            )
            font_ids["F0"] = add(
                (f"<< /Type /Font /Subtype /Type0 /BaseFont /TestCJK /Encoding /Identity-H "
                 f"/DescendantFonts [{cid_id} 0 R] /ToUnicode {cmap_id} 0 R >>").encode("latin-1")
            )

        image_ids = {}
        for image in self.images:
            payload = zlib.compress(image["data"])
            image_ids[image["name"]] = add(
                (f"<< /Type /XObject /Subtype /Image /Width {image['width']} "
                 f"/Height {image['height']} /ColorSpace /DeviceRGB "
                 f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(payload)} >>\n"
                 f"stream\n").encode("latin-1") + payload + b"\nendstream"
            )
        resources = "<< /Font << " + " ".join(
            f"/{key} {num} 0 R" for key, num in font_ids.items()
        ) + " >>"
        if image_ids:
            resources += " /XObject << " + " ".join(
                f"/{name} {num} 0 R" for name, num in image_ids.items()
            ) + " >>"
        resources += " >>"

        page_ids = []
        for page in self.pages:
            content = b"\n".join(page.parts)
            compressed = zlib.compress(content)
            stream_id = add(
                (f"<< /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n")
                .encode("latin-1") + compressed + b"\nendstream"
            )
            page_ids.append(add(
                (f"<< /Type /Page /Parent {pages_id} 0 R "
                 f"/MediaBox [0 0 {page.width:.2f} {page.height:.2f}] "
                 f"/Resources {resources} /Contents {stream_id} 0 R >>").encode("latin-1")
            ))

        objects[pages_id - 1] = (
            f"<< /Type /Pages /Count {len(page_ids)} /Kids ["
            + " ".join(f"{num} 0 R" for num in page_ids) + "] >>"
        ).encode("latin-1")

        buffer = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for index, payload in enumerate(objects, start=1):
            offsets.append(len(buffer))
            buffer += f"{index} 0 obj\n".encode("latin-1") + payload + b"\nendobj\n"
        xref = len(buffer)
        buffer += f"xref\n0 {len(objects) + 1}\n".encode("latin-1")
        buffer += b"0000000000 65535 f \n"
        for offset in offsets[1:]:
            buffer += f"{offset:010d} 00000 n \n".encode("latin-1")
        buffer += (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode("latin-1")
        with open(path, "wb") as handle:
            handle.write(bytes(buffer))
