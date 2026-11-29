"""Content-stream interpreter: turns page operators into positioned glyphs.

The output is deliberately low level. Layout decisions live in :mod:`layout`;
this module only answers "which characters are on the page, where, in what font
and at what size", plus the vector graphics (rules and rectangles) that later
identify tables and figure boxes.
"""

from __future__ import annotations

import math

from .fonts import build_font
from .pdfobj import Keyword, Name, Stream

_WS = b"\x00\t\n\x0c\r "
_DELIM = b"()<>[]{}/%"


# --------------------------------------------------------------------------
# matrix helpers (row-vector convention: p' = p x M)
# --------------------------------------------------------------------------

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(m, n):
    a1, b1, c1, d1, e1, f1 = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def translate(tx, ty):
    return (1.0, 0.0, 0.0, 1.0, tx, ty)


def apply(m, x, y):
    a, b, c, d, e, f = m
    return (x * a + y * c + e, x * b + y * d + f)


def scale_of(m) -> float:
    det = m[0] * m[3] - m[1] * m[2]
    return math.sqrt(abs(det)) or 1.0


class Glyph:
    """One rendered character with its device-space box."""

    __slots__ = ("text", "x0", "y0", "x1", "y1", "size", "font", "bold", "italic",
                 "hidden", "guessed", "seq", "baseline", "color", "rotated")

    def __init__(self, text, box, size, font, bold, italic, hidden, guessed, seq,
                 baseline, color, rotated=False):
        self.text = text
        self.x0, self.y0, self.x1, self.y1 = box
        self.size = size
        self.font = font
        self.bold = bold
        self.italic = italic
        self.hidden = hidden
        self.guessed = guessed
        self.seq = seq
        self.baseline = baseline
        self.color = color
        self.rotated = rotated

    @property
    def width(self) -> float:
        return self.x1 - self.x0


class Rule:
    """A thin filled rectangle or stroked line, kept for table detection."""

    __slots__ = ("x0", "y0", "x1", "y1")

    def __init__(self, x0, y0, x1, y1):
        self.x0, self.y0 = min(x0, x1), min(y0, y1)
        self.x1, self.y1 = max(x0, x1), max(y0, y1)

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def horizontal(self) -> bool:
        return self.height <= max(2.5, 0.10 * self.width) and self.width > 12

    @property
    def vertical(self) -> bool:
        return self.width <= max(2.5, 0.10 * self.height) and self.height > 12


class ImageBox:
    __slots__ = ("x0", "y0", "x1", "y1", "stream")

    def __init__(self, box, stream=None):
        self.x0, self.y0, self.x1, self.y1 = box
        # The XObject stream is kept so the OCR fallback can decode the pixels
        # without a renderer.
        self.stream = stream


class PageContent:
    def __init__(self, index, width, height):
        self.index = index          # 0-based page index
        self.width = width
        self.height = height
        self.glyphs: list[Glyph] = []
        self.rules: list[Rule] = []
        self.images: list[ImageBox] = []
        self.rotation = 0
        self.skewed = False
        self._seq = 0

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def rotate(self, degrees: int) -> None:
        """Rotate device boxes so coordinates match the displayed page."""
        if degrees == 0:
            return
        w, h = self.width, self.height
        if degrees == 90:
            transform = lambda x, y: (h - y, x)  # noqa: E731
            self.width, self.height = h, w
        elif degrees == 180:
            transform = lambda x, y: (w - x, h - y)  # noqa: E731
        elif degrees == 270:
            transform = lambda x, y: (y, w - x)  # noqa: E731
            self.width, self.height = h, w
        else:
            return
        for glyph in self.glyphs:
            x0, y0 = transform(glyph.x0, glyph.y0)
            x1, y1 = transform(glyph.x1, glyph.y1)
            glyph.x0, glyph.x1 = min(x0, x1), max(x0, x1)
            glyph.y0, glyph.y1 = min(y0, y1), max(y0, y1)
            glyph.baseline = glyph.y1
        for rule in self.rules:
            x0, y0 = transform(rule.x0, rule.y0)
            x1, y1 = transform(rule.x1, rule.y1)
            rule.x0, rule.x1 = min(x0, x1), max(x0, x1)
            rule.y0, rule.y1 = min(y0, y1), max(y0, y1)
        for image in self.images:
            x0, y0 = transform(image.x0, image.y0)
            x1, y1 = transform(image.x1, image.y1)
            image.x0, image.x1 = min(x0, x1), max(x0, x1)
            image.y0, image.y1 = min(y0, y1), max(y0, y1)
        self.rotation = degrees


# --------------------------------------------------------------------------
# tokenizer
# --------------------------------------------------------------------------

class _Tokenizer:
    """Yields numbers, names, strings, nested arrays/dicts and operators."""

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.n = len(data)

    def skip_ws(self):
        data, n = self.data, self.n
        i = self.pos
        while i < n:
            c = data[i]
            if c in _WS:
                i += 1
            elif c == 0x25:
                while i < n and data[i] not in (0x0A, 0x0D):
                    i += 1
            else:
                break
        self.pos = i

    def next(self):
        self.skip_ws()
        data, n = self.data, self.n
        if self.pos >= n:
            return None
        c = data[self.pos]
        if c == 0x2F:  # name
            i = self.pos + 1
            while i < n and data[i] not in _WS and data[i] not in _DELIM:
                i += 1
            name = data[self.pos + 1:i].decode("latin-1")
            self.pos = i
            return Name(name)
        if c == 0x5B:  # array
            self.pos += 1
            return self._array()
        if c == 0x3C:
            if data[self.pos:self.pos + 2] == b"<<":
                self.pos += 2
                return self._dict()
            end = data.find(b">", self.pos)
            if end == -1:
                end = n
            hexdigits = bytes(
                ch for ch in data[self.pos + 1:end]
                if ch in b"0123456789abcdefABCDEF"
            )
            self.pos = end + 1
            if len(hexdigits) % 2:
                hexdigits += b"0"
            return ("string", bytes.fromhex(hexdigits.decode("ascii")))
        if c == 0x28:  # literal string
            return ("string", self._literal())
        if c in b"]>":  # stray closer
            self.pos += 1
            return Keyword(chr(c))
        i = self.pos
        while i < n and data[i] not in _WS and data[i] not in _DELIM:
            i += 1
        if i == self.pos:
            i += 1
        token = data[self.pos:i]
        self.pos = i
        try:
            text = token.decode("latin-1")
        except UnicodeDecodeError:
            return ("string", token)
        if not text:
            return ""
        if text[0] in "+-.0123456789":
            try:
                return float(text) if "." in text else int(text)
            except ValueError:
                pass
        return Keyword(text)

    def _array(self) -> list:
        items = []
        while True:
            token = self.next()
            if token is None:
                return items
            if isinstance(token, Keyword) and token == "]":
                return items
            if token == "":
                continue
            items.append(token)

    def _dict(self) -> dict:
        result = {}
        key = None
        while True:
            token = self.next()
            if token is None:
                return result
            if isinstance(token, Keyword) and token == ">>":
                return result
            if key is None:
                key = token
            else:
                result[str(key)] = token
                key = None

    def _literal(self) -> bytes:
        data, n = self.data, self.n
        i = self.pos + 1
        depth = 1
        out = bytearray()
        while i < n:
            c = data[i]
            if c == 0x5C:
                i += 1
                if i >= n:
                    break
                esc = data[i]
                table = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}
                if esc in table:
                    out.append(table[esc])
                    i += 1
                elif esc in b"01234567":
                    digits = bytearray()
                    while i < n and len(digits) < 3 and data[i] in b"01234567":
                        digits.append(data[i])
                        i += 1
                    out.append(int(digits, 8) & 0xFF)
                elif esc in (0x0A, 0x0D):
                    if esc == 0x0D and data[i + 1:i + 2] == b"\n":
                        i += 1
                    i += 1
                else:
                    out.append(esc)
                    i += 1
                continue
            if c == 0x28:
                depth += 1
                out.append(c)
            elif c == 0x29:
                depth -= 1
                if depth == 0:
                    self.pos = i + 1
                    return bytes(out)
                out.append(c)
            else:
                out.append(c)
            i += 1
        self.pos = n
        return bytes(out)


# --------------------------------------------------------------------------
# interpreter
# --------------------------------------------------------------------------

_ASCENT = 0.74
_DESCENT = -0.22


class _State:
    __slots__ = ("ctm", "tc", "tw", "tz", "tl", "ts", "tr", "font", "size", "color")

    def __init__(self):
        self.ctm = IDENTITY
        self.tc = 0.0
        self.tw = 0.0
        self.tz = 1.0
        self.tl = 0.0
        self.ts = 0.0
        self.tr = 0
        self.font = None
        self.size = 0.0
        self.color = "#000000"

    def copy(self):
        other = _State()
        for slot in self.__slots__:
            setattr(other, slot, getattr(self, slot))
        return other


_PAINT_OPS = {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"}


class PageInterpreter:
    def __init__(self, doc, page_index: int):
        self.doc = doc
        self.page_index = page_index
        self.out: PageContent | None = None
        self.origin = (0.0, 0.0)
        self.height = 0.0

    # -- entry point -----------------------------------------------------
    def run(self, page: dict, content: bytes | None = None) -> PageContent:
        x0, y0, x1, y1 = self.doc.page_box(page)
        width, height = abs(x1 - x0), abs(y1 - y0)
        out = PageContent(self.page_index, width, height)
        self.out = out
        self.origin = (x0, y0)
        self.height = height
        resources = self.doc.resources(page)
        data = content if content is not None else self.doc.page_content(page)
        self._execute(data, resources, IDENTITY, 0)
        rotate = self.doc.resolve(page.get("Rotate"))
        if isinstance(rotate, (int, float)):
            out.rotate(int(rotate) % 360)
        return out

    # -- device space ----------------------------------------------------
    def _device_box(self, m, lx0, ly0, lx1, ly1):
        points = [apply(m, lx0, ly0), apply(m, lx1, ly0),
                  apply(m, lx1, ly1), apply(m, lx0, ly1)]
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        ox, oy = self.origin
        top = self.height + oy
        return (
            min(xs) - ox,
            top - max(ys),
            max(xs) - ox,
            top - min(ys),
        )

    def _execute(self, data: bytes, resources: dict, base_ctm, depth: int) -> None:
        if depth > 6 or not data:
            return
        out = self.out
        tok = _Tokenizer(data)
        operands: list = []
        stack: list[_State] = []
        state = _State()
        state.ctm = mul(base_ctm, state.ctm) if base_ctm != IDENTITY else IDENTITY
        tm = IDENTITY
        tlm = IDENTITY
        font_cache: dict[str, object] = {}
        path: list[tuple[str, tuple]] = []
        current = (0.0, 0.0)
        subpath_start = (0.0, 0.0)
        while True:
            token = tok.next()
            if token is None:
                break
            if token == "":
                continue
            if not isinstance(token, Keyword):
                operands.append(token)
                continue
            op = str(token)
            try:
                if op == "q":
                    stack.append(state.copy())
                elif op == "Q":
                    if stack:
                        state = stack.pop()
                elif op == "cm" and len(operands) >= 6:
                    state.ctm = mul(tuple(float(v) for v in operands[-6:]), state.ctm)
                elif op == "BT":
                    tm = tlm = IDENTITY
                elif op == "Tf" and len(operands) >= 2:
                    key = str(operands[-2])
                    font = font_cache.get(key)
                    if font is None:
                        font = build_font(resources, key, self.doc)
                        font_cache[key] = font
                    state.font = font
                    state.size = float(operands[-1])
                elif op == "Tc" and operands:
                    state.tc = float(operands[-1])
                elif op == "Tw" and operands:
                    state.tw = float(operands[-1])
                elif op == "Tz" and operands:
                    state.tz = float(operands[-1]) / 100.0
                elif op == "TL" and operands:
                    state.tl = float(operands[-1])
                elif op == "Ts" and operands:
                    state.ts = float(operands[-1])
                elif op == "Tr" and operands:
                    state.tr = int(operands[-1])
                elif op == "Td" and len(operands) >= 2:
                    tlm = mul(translate(float(operands[-2]), float(operands[-1])), tlm)
                    tm = tlm
                elif op == "TD" and len(operands) >= 2:
                    state.tl = -float(operands[-1])
                    tlm = mul(translate(float(operands[-2]), float(operands[-1])), tlm)
                    tm = tlm
                elif op == "Tm" and len(operands) >= 6:
                    tlm = tuple(float(v) for v in operands[-6:])
                    tm = tlm
                elif op == "T*":
                    tlm = mul(translate(0.0, -state.tl), tlm)
                    tm = tlm
                elif op == "Tj" and operands:
                    payload = operands[-1]
                    if isinstance(payload, tuple):
                        tm = self._show(payload[1], state, tm)
                elif op == "TJ" and operands:
                    array = operands[-1]
                    if isinstance(array, list):
                        for item in array:
                            if isinstance(item, tuple):
                                tm = self._show(item[1], state, tm)
                            elif isinstance(item, (int, float)):
                                shift = float(item) / 1000.0 * state.size * state.tz
                                tm = mul(translate(-shift, 0.0), tm)
                elif op == "'" and operands:
                    tlm = mul(translate(0.0, -state.tl), tlm)
                    tm = tlm
                    payload = operands[-1]
                    if isinstance(payload, tuple):
                        tm = self._show(payload[1], state, tm)
                elif op == '"' and len(operands) >= 3:
                    state.tw = float(operands[-3])
                    state.tc = float(operands[-2])
                    tlm = mul(translate(0.0, -state.tl), tlm)
                    tm = tlm
                    payload = operands[-1]
                    if isinstance(payload, tuple):
                        tm = self._show(payload[1], state, tm)
                elif op == "re" and len(operands) >= 4:
                    x, y, w, h = (float(v) for v in operands[-4:])
                    box = self._device_box(state.ctm, x, y, x + w, y + h)
                    path.append(("rect", box))
                elif op == "m" and len(operands) >= 2:
                    current = (float(operands[-2]), float(operands[-1]))
                    subpath_start = current
                elif op == "l" and len(operands) >= 2:
                    point = (float(operands[-2]), float(operands[-1]))
                    path.append(("line", (current, point, state.ctm)))
                    current = point
                elif op in ("c", "v", "y") and len(operands) >= 4:
                    point = (float(operands[-2]), float(operands[-1]))
                    path.append(("line", (current, point, state.ctm)))
                    current = point
                elif op == "h":
                    current = subpath_start
                elif op == "Do" and operands:
                    self._do_xobject(str(operands[-1]), resources, state, depth)
                elif op in ("rg", "g"):
                    if op == "rg" and len(operands) >= 3:
                        rgb = [max(0, min(255, int(round(float(v) * 255))))
                               for v in operands[-3:]]
                        state.color = "#%02x%02x%02x" % tuple(rgb)
                    elif op == "g" and operands:
                        level = max(0, min(255, int(round(float(operands[-1]) * 255))))
                        state.color = "#%02x%02x%02x" % (level, level, level)
                elif op == "BI":
                    self._skip_inline_image(tok)
                elif op in _PAINT_OPS:
                    if op != "n":
                        self._emit_path(path)
                    path = []
            except (TypeError, ValueError, ZeroDivisionError, IndexError):
                pass
            operands = []

    def _emit_path(self, path) -> None:
        out = self.out
        for kind, payload in path:
            if kind == "rect":
                box = payload
                if (box[2] - box[0]) > 0.3 and (box[3] - box[1]) > 0.3:
                    out.rules.append(Rule(*box))
            else:
                start, end, ctm = payload
                box = self._device_box(ctm, min(start[0], end[0]), min(start[1], end[1]),
                                       max(start[0], end[0]), max(start[1], end[1]))
                rule = Rule(*box)
                if rule.width > 12 or rule.height > 12:
                    out.rules.append(rule)

    def _skip_inline_image(self, tok: _Tokenizer) -> None:
        data = tok.data
        start = data.find(b"ID", tok.pos)
        if start == -1:
            tok.pos = len(data)
            return
        end = data.find(b"EI", start + 2)
        tok.pos = len(data) if end == -1 else end + 2

    def _do_xobject(self, name: str, resources: dict, state: _State, depth: int) -> None:
        xobjects = self.doc.resolve(resources.get("XObject")) if isinstance(resources, dict) else None
        if not isinstance(xobjects, dict):
            return
        obj = self.doc.resolve(xobjects.get(name))
        if not isinstance(obj, Stream):
            return
        subtype = str(self.doc.resolve(obj.dic.get("Subtype")) or "")
        if subtype == "Form":
            matrix = self.doc.resolve(obj.dic.get("Matrix"))
            m = IDENTITY
            if isinstance(matrix, list) and len(matrix) == 6:
                try:
                    m = tuple(float(self.doc.resolve(v)) for v in matrix)
                except (TypeError, ValueError):
                    m = IDENTITY
            form_resources = self.doc.resolve(obj.dic.get("Resources"))
            if not isinstance(form_resources, dict):
                form_resources = resources
            self._execute(obj.decode(), form_resources, mul(m, state.ctm), depth + 1)
        elif subtype == "Image":
            box = self._device_box(state.ctm, 0.0, 0.0, 1.0, 1.0)
            if (box[2] - box[0]) > 1 and (box[3] - box[1]) > 1:
                self.out.images.append(ImageBox(box, obj))

    def _show(self, payload: bytes, state: _State, tm):
        font = state.font
        if font is None or not payload:
            return tm
        full = mul(tm, state.ctm)
        size_dev = state.size * scale_of(full)
        hidden = state.tr == 3
        rise = state.ts
        for code, text, width, guessed in font.decode(payload):
            advance = (width * state.size + state.tc) * state.tz
            if code == 32 and not font.composite:
                advance += state.tw * state.tz
            if text:
                box = self._device_box(full, 0.0, _DESCENT * state.size + rise,
                                       max(width * state.size * state.tz, 0.1),
                                       _ASCENT * state.size + rise)
                baseline_point = apply(full, 0.0, rise)
                baseline = self.height + self.origin[1] - baseline_point[1]
                rotated = abs(full[1]) > 0.05 or abs(full[2]) > 0.05
                if rotated:
                    # Slightly skewed baselines (scans, bad PDF export) shift
                    # every box; record it so the result is not silently wrong.
                    self.out.skewed = True
                self.out.glyphs.append(Glyph(
                    text, box, size_dev, font.base_font or font.name,
                    font.bold, font.italic, hidden, guessed,
                    self.out.next_seq(), baseline, state.color, rotated,
                ))
            tm = mul(translate(advance, 0.0), tm)
            full = mul(tm, state.ctm)
        return tm


def extract_page(doc, page_index: int, page: dict) -> PageContent:
    return PageInterpreter(doc, page_index).run(page)
