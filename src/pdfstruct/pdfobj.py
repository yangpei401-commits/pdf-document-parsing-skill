"""Dependency-free PDF object and stream reader.

This module knows just enough PDF to recover what a document-parsing skill needs:
the object graph, the page tree, decoded content streams, font dictionaries and
the text-showing operators with their matrices. It deliberately does not attempt
to render, validate signatures or interpret annotations.

Design notes
------------
* Objects are recovered by scanning for ``N G obj`` markers rather than by
  following the cross-reference table. Broken and incrementally-updated files
  therefore still parse; the trade-off is that we trust the last occurrence of an
  object number, which is what a viewer does too.
* Compressed object streams (``/Type /ObjStm``) are expanded after the scan, and
  never overwrite an object that was found uncompressed.
* Streams are kept as raw byte slices and decoded lazily.
"""

from __future__ import annotations

import re
import zlib

WHITESPACE = b"\x00\t\n\x0c\r "
DELIMITERS = b"()<>[]{}/%"
_WS = frozenset(WHITESPACE)
_DELIM = frozenset(DELIMITERS)


class PdfError(Exception):
    """Raised when the file cannot be read as PDF at all."""


class Name(str):
    """A PDF name object (``/Type``); stored without the leading slash."""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "/" + str(self)


class Ref:
    """An indirect reference ``num gen R``."""

    __slots__ = ("num", "gen")

    def __init__(self, num: int, gen: int = 0) -> None:
        self.num = num
        self.gen = gen

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Ref({self.num},{self.gen})"

    def __eq__(self, other) -> bool:
        return isinstance(other, Ref) and other.num == self.num

    def __hash__(self) -> int:
        return hash(("ref", self.num))


class Keyword(str):
    """A bare keyword token (``true``, ``endobj``, ``stream``...)."""

    __slots__ = ()


class Stream:
    """A stream object: dictionary plus undecoded payload."""

    __slots__ = ("dic", "raw", "_doc", "_decoded")

    def __init__(self, dic: dict, raw: bytes, doc: "PdfDocument") -> None:
        self.dic = dic
        self.raw = raw
        self._doc = doc
        self._decoded = None

    def decode(self) -> bytes:
        if self._decoded is None:
            length = self._doc.resolve(self.dic.get("Length"))
            data = self.raw
            if isinstance(length, int) and 0 <= length <= len(data):
                # Keep the declared length only when it agrees with the payload
                # boundary we found; otherwise the marker scan is more reliable.
                data = data[:length] if len(data) - length <= 2 else data
            filt = self._doc.resolve(self.dic.get("Filter"))
            parms = self._doc.resolve(self.dic.get("DecodeParms"))
            self._decoded = _decode_filters(data, filt, parms, self._doc)
        return self._decoded


# --------------------------------------------------------------------------
# filter plumbing
# --------------------------------------------------------------------------

def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _decode_filters(data: bytes, filters, parms, doc) -> bytes:
    filters = _as_list(doc.resolve(filters))
    parms = _as_list(doc.resolve(parms))
    out = data
    for index, name in enumerate(filters):
        name = str(doc.resolve(name))
        param = doc.resolve(parms[index]) if index < len(parms) else None
        if not isinstance(param, dict):
            param = {}
        if name in ("FlateDecode", "Fl"):
            out = _inflate(out)
            out = _apply_predictor(out, param, doc)
        elif name in ("LZWDecode", "LZW"):
            early = doc.resolve(param.get("EarlyChange"))
            out = _lzw(out, early=1 if early is None else int(early))
            out = _apply_predictor(out, param, doc)
        elif name in ("ASCIIHexDecode", "AHx"):
            out = _ascii_hex(out)
        elif name in ("ASCII85Decode", "A85"):
            out = _ascii85(out)
        elif name in ("RunLengthDecode", "RL"):
            out = _run_length(out)
        else:
            # Image codecs (DCT, JBIG2, CCITT, JPX) are not needed for text and
            # are left encoded; the caller only inspects stencil masks.
            return out
    return out


def _inflate(data: bytes) -> bytes:
    for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
        try:
            return zlib.decompress(data, wbits)
        except zlib.error:
            continue
    # Tolerate a truncated or trailing-garbage stream: decompress what we can.
    try:
        obj = zlib.decompressobj(zlib.MAX_WBITS)
        return obj.decompress(data)
    except zlib.error:
        return b""


def _apply_predictor(data: bytes, param: dict, doc) -> bytes:
    predictor = doc.resolve(param.get("Predictor"))
    if not isinstance(predictor, int) or predictor < 10:
        return data
    columns = doc.resolve(param.get("Columns")) or 1
    colors = doc.resolve(param.get("Colors")) or 1
    bpc = doc.resolve(param.get("BitsPerComponent")) or 8
    bpp = max(1, (int(colors) * int(bpc) + 7) // 8)
    row_len = (int(columns) * int(colors) * int(bpc) + 7) // 8
    out = bytearray()
    prev = bytearray(row_len)
    pos = 0
    while pos + 1 + row_len <= len(data):
        tag = data[pos]
        row = bytearray(data[pos + 1:pos + 1 + row_len])
        pos += 1 + row_len
        if tag == 0:
            pass
        elif tag == 1:  # Sub
            for i in range(bpp, row_len):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif tag == 2:  # Up
            for i in range(row_len):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif tag == 3:  # Average
            for i in range(row_len):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif tag == 4:  # Paeth
            for i in range(row_len):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                row[i] = (row[i] + pred) & 0xFF
        out += row
        prev = row
    if pos < len(data):
        out += data[pos:]
    return bytes(out)


def _ascii_hex(data: bytes) -> bytes:
    cleaned = re.sub(rb"[^0-9A-Fa-f]", b"", data.split(b">")[0])
    if len(cleaned) % 2:
        cleaned += b"0"
    return bytes.fromhex(cleaned.decode("ascii"))


def _ascii85(data: bytes) -> bytes:
    data = data.strip()
    if data.startswith(b"<~"):
        data = data[2:]
    end = data.find(b"~>")
    if end != -1:
        data = data[:end]
    try:
        import base64

        return base64.a85decode(data, adobe=False)
    except Exception:
        return b""


def _run_length(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        n = data[i]
        i += 1
        if n == 128:
            break
        if n < 128:
            out += data[i:i + n + 1]
            i += n + 1
        else:
            out += data[i:i + 1] * (257 - n)
            i += 1
    return bytes(out)


def _lzw(data: bytes, early: int = 1) -> bytes:
    out = bytearray()
    table = {i: bytes([i]) for i in range(256)}
    next_code = 258
    code_len = 9
    bitbuf = 0
    bitcount = 0
    prev = None
    for byte in data:
        bitbuf = (bitbuf << 8) | byte
        bitcount += 8
        while bitcount >= code_len:
            bitcount -= code_len
            code = (bitbuf >> bitcount) & ((1 << code_len) - 1)
            if code == 256:
                table = {i: bytes([i]) for i in range(256)}
                next_code, code_len, prev = 258, 9, None
                continue
            if code == 257:
                return bytes(out)
            if prev is None:
                entry = table.get(code, b"")
                out += entry
                prev = entry
                continue
            if code in table:
                entry = table[code]
                table[next_code] = prev + entry[:1]
            else:
                entry = prev + prev[:1]
                table[next_code] = entry
            out += entry
            next_code += 1
            prev = entry
            if next_code + early >= (1 << code_len) and code_len < 12:
                code_len += 1
    return bytes(out)


# --------------------------------------------------------------------------
# object parsing
# --------------------------------------------------------------------------

_OBJ_RE = re.compile(rb"(?<![0-9])(\d{1,10})\s+(\d{1,5})\s+obj\b")


class _Parser:
    """Recursive-descent parser for one PDF value."""

    def __init__(self, data: bytes, pos: int) -> None:
        self.data = data
        self.pos = pos

    def skip_ws(self) -> None:
        data, n = self.data, len(self.data)
        i = self.pos
        while i < n:
            c = data[i]
            if c in _WS:
                i += 1
            elif c == 0x25:  # '%' comment
                while i < n and data[i] not in (0x0A, 0x0D):
                    i += 1
            else:
                break
        self.pos = i

    def parse(self):
        self.skip_ws()
        data, n = self.data, len(self.data)
        if self.pos >= n:
            raise PdfError("unexpected end of file")
        c = data[self.pos]
        if c == 0x2F:  # '/'
            return self._name()
        if c == 0x3C:  # '<'
            if data[self.pos:self.pos + 2] == b"<<":
                return self._dict()
            return self._hex_string()
        if c == 0x5B:  # '['
            return self._array()
        if c == 0x28:  # '('
            return self._literal_string()
        return self._number_or_keyword()

    def _name(self):
        data, n = self.data, len(self.data)
        i = self.pos + 1
        start = i
        while i < n and data[i] not in _WS and data[i] not in _DELIM:
            i += 1
        raw = data[start:i]
        self.pos = i
        if b"#" in raw:
            out = bytearray()
            j = 0
            while j < len(raw):
                if raw[j:j + 1] == b"#" and j + 2 < len(raw):
                    try:
                        out.append(int(raw[j + 1:j + 3], 16))
                        j += 3
                        continue
                    except ValueError:
                        pass
                out.append(raw[j])
                j += 1
            raw = bytes(out)
        return Name(raw.decode("latin-1"))

    def _dict(self):
        self.pos += 2
        result = {}
        while True:
            self.skip_ws()
            if self.data[self.pos:self.pos + 2] == b">>":
                self.pos += 2
                return result
            if self.pos >= len(self.data):
                return result
            key = self.parse()
            value = self.parse()
            if isinstance(key, Name):
                result[str(key)] = value

    def _array(self):
        self.pos += 1
        result = []
        while True:
            self.skip_ws()
            if self.pos >= len(self.data):
                return result
            if self.data[self.pos] == 0x5D:  # ']'
                self.pos += 1
                return result
            result.append(self.parse())

    def _hex_string(self) -> bytes:
        end = self.data.find(b">", self.pos)
        if end == -1:
            end = len(self.data)
        raw = re.sub(rb"[^0-9A-Fa-f]", b"", self.data[self.pos + 1:end])
        self.pos = end + 1
        if len(raw) % 2:
            raw += b"0"
        return bytes.fromhex(raw.decode("ascii"))

    def _literal_string(self) -> bytes:
        data, n = self.data, len(self.data)
        i = self.pos + 1
        depth = 1
        out = bytearray()
        while i < n:
            c = data[i]
            if c == 0x5C:  # backslash
                i += 1
                if i >= n:
                    break
                esc = data[i]
                mapping = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}
                if esc in mapping:
                    out.append(mapping[esc])
                    i += 1
                elif esc in b"01234567":
                    oct_digits = bytearray()
                    while i < n and len(oct_digits) < 3 and data[i] in b"01234567":
                        oct_digits.append(data[i])
                        i += 1
                    out.append(int(oct_digits, 8) & 0xFF)
                elif esc == 0x0A:
                    i += 1
                elif esc == 0x0D:
                    i += 2 if data[i + 1:i + 2] == b"\n" else 1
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

    def _number_or_keyword(self):
        data, n = self.data, len(self.data)
        i = self.pos
        start = i
        while i < n and data[i] not in _WS and data[i] not in _DELIM:
            i += 1
        token = data[start:i]
        self.pos = i
        if not token:
            self.pos += 1
            return Keyword("")
        if token[:1] in b"+-.0123456789":
            try:
                value = float(token) if b"." in token else int(token)
            except ValueError:
                return Keyword(token.decode("latin-1"))
            # Look ahead for "G R" which turns a bare integer into a reference.
            save = self.pos
            if isinstance(value, int) and value >= 0:
                self.skip_ws()
                gen_start = self.pos
                j = self.pos
                while j < n and data[j] in b"0123456789":
                    j += 1
                if j > gen_start:
                    gen = int(data[gen_start:j])
                    self.pos = j
                    self.skip_ws()
                    if self.data[self.pos:self.pos + 1] == b"R" and (
                        self.pos + 1 >= n or self.data[self.pos + 1] in _WS or self.data[self.pos + 1] in _DELIM
                    ):
                        self.pos += 1
                        return Ref(value, gen)
            self.pos = save
            return value
        name = token.decode("latin-1")
        if name == "true":
            return True
        if name == "false":
            return False
        if name == "null":
            return None
        return Keyword(name)


class PdfDocument:
    """Read-only view of a PDF file's object graph and page tree."""

    def __init__(self, data: bytes) -> None:
        if not data:
            raise PdfError("empty file")
        if b"%PDF" not in data[:1024]:
            raise PdfError("not a PDF (missing %PDF header)")
        self.data = data
        # A transfer cut short leaves no %%EOF, and the objects that were never
        # received are silently absent. Say so instead of presenting a partial
        # document as a complete one.
        self.truncated = b"%%EOF" not in data[-2048:]
        self.objects: dict[int, object] = {}
        self.trailer: dict = {}
        self._scan_objects()
        self._expand_object_streams()
        self._read_trailer()
        self.pages = self._build_page_tree()
        if not self.pages:
            raise PdfError("no pages found")

    # -- construction ----------------------------------------------------
    def _scan_objects(self) -> None:
        data = self.data
        for match in _OBJ_RE.finditer(data):
            num = int(match.group(1))
            try:
                parser = _Parser(data, match.end())
                value = parser.parse()
            except (PdfError, IndexError, ValueError, RecursionError):
                continue
            if isinstance(value, dict):
                parser.skip_ws()
                if data[parser.pos:parser.pos + 6] == b"stream":
                    raw, parser = self._read_stream_bytes(value, parser.pos + 6)
                    value = Stream(value, raw, self)
            self.objects[num] = value

    def _read_stream_bytes(self, dic: dict, pos: int):
        data = self.data
        if data[pos:pos + 2] == b"\r\n":
            pos += 2
        elif data[pos:pos + 1] in (b"\n", b"\r"):
            pos += 1
        length = dic.get("Length")
        if isinstance(length, int) and length >= 0:
            end = pos + length
            tail = data[end:end + 32].lstrip(WHITESPACE)
            if tail.startswith(b"endstream"):
                start = data.find(b"endstream", end)
                return data[pos:end], _Parser(data, start + 9)
        start = data.find(b"endstream", pos)
        if start == -1:
            start = len(data)
        raw = data[pos:start]
        if raw.endswith(b"\r\n"):
            raw = raw[:-2]
        elif raw.endswith((b"\n", b"\r")):
            raw = raw[:-1]
        return raw, _Parser(data, start + 9)

    def _expand_object_streams(self) -> None:
        streams = [
            (num, obj) for num, obj in list(self.objects.items())
            if isinstance(obj, Stream) and str(self.resolve(obj.dic.get("Type"))) == "ObjStm"
        ]
        for _, stream in streams:
            try:
                payload = stream.decode()
            except Exception:
                continue
            count = self.resolve(stream.dic.get("N"))
            first = self.resolve(stream.dic.get("First"))
            if not isinstance(count, int) or not isinstance(first, int):
                continue
            header = payload[:first]
            numbers = [int(x) for x in re.findall(rb"-?\d+", header)]
            pairs = list(zip(numbers[0::2], numbers[1::2]))[:count]
            for obj_num, offset in pairs:
                if obj_num in self.objects:
                    continue
                try:
                    parser = _Parser(payload, first + offset)
                    self.objects[obj_num] = parser.parse()
                except (PdfError, IndexError, ValueError, RecursionError):
                    continue

    def _read_trailer(self) -> None:
        for match in re.finditer(rb"trailer", self.data):
            try:
                value = _Parser(self.data, match.end()).parse()
            except (PdfError, IndexError, ValueError):
                continue
            if isinstance(value, dict):
                self.trailer.update(value)
        if not self.trailer.get("Root"):
            for num, obj in self.objects.items():
                if isinstance(obj, Stream) and str(self.resolve(obj.dic.get("Type"))) == "XRef":
                    if obj.dic.get("Root"):
                        self.trailer["Root"] = obj.dic["Root"]
                elif isinstance(obj, dict) and str(self.resolve(obj.get("Type"))) == "Catalog":
                    self.trailer.setdefault("Root", Ref(num))

    def _build_page_tree(self) -> list[dict]:
        catalog = self.resolve(self.trailer.get("Root"))
        pages: list[dict] = []
        if isinstance(catalog, dict):
            root = self.resolve(catalog.get("Pages"))
            self._walk_pages(root, {}, pages, depth=0)
        if not pages:
            for num in sorted(self.objects):
                obj = self.objects[num]
                if isinstance(obj, dict) and str(self.resolve(obj.get("Type"))) == "Page":
                    pages.append(obj)
        return pages

    def _walk_pages(self, node, inherited: dict, out: list, depth: int) -> None:
        if depth > 32 or not isinstance(node, dict):
            return
        attributes = dict(inherited)
        for key in ("Resources", "MediaBox", "CropBox", "Rotate"):
            if key in node:
                attributes[key] = node[key]
        kids = self.resolve(node.get("Kids"))
        if isinstance(kids, list):
            for kid in kids:
                self._walk_pages(self.resolve(kid), attributes, out, depth + 1)
            return
        if str(self.resolve(node.get("Type"))) == "Page" or "Contents" in node:
            page = dict(node)
            for key, value in attributes.items():
                page.setdefault(key, value)
            out.append(page)

    # -- lookup ----------------------------------------------------------
    def resolve(self, value, depth: int = 0):
        while isinstance(value, Ref) and depth < 32:
            value = self.objects.get(value.num)
            depth += 1
        return value

    def page_content(self, page: dict) -> bytes:
        contents = self.resolve(page.get("Contents"))
        if isinstance(contents, Stream):
            return contents.decode()
        if isinstance(contents, list):
            chunks = []
            for item in contents:
                item = self.resolve(item)
                if isinstance(item, Stream):
                    chunks.append(item.decode())
            return b"\n".join(chunks)
        return b""

    def resources(self, page: dict) -> dict:
        value = self.resolve(page.get("Resources"))
        return value if isinstance(value, dict) else {}

    def page_box(self, page: dict) -> tuple[float, float, float, float]:
        box = self.resolve(page.get("CropBox")) or self.resolve(page.get("MediaBox"))
        if isinstance(box, list) and len(box) == 4:
            values = []
            for item in box:
                item = self.resolve(item)
                values.append(float(item) if isinstance(item, (int, float)) else 0.0)
            x0, y0, x1, y1 = values
            if x1 < x0:
                x0, x1 = x1, x0
            if y1 < y0:
                y0, y1 = y1, y0
            return (x0, y0, x1, y1)
        return (0.0, 0.0, 612.0, 792.0)
