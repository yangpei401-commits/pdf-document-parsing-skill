"""Font decoding: character codes to Unicode, plus glyph advances.

PDF text is stored as glyph codes that only mean something together with the font
dictionary. Recovering the actual characters therefore needs, in order of
preference: the /ToUnicode CMap, an /Encoding with /Differences glyph names, or a
named base encoding. Everything else is a best-effort guess and is flagged as
such so the caller can report low confidence instead of inventing text.
"""

from __future__ import annotations

import re

from .pdfobj import Name, Stream

# A subset of the Adobe Glyph List covering Latin text, Greek, common math and
# the TeX ligatures that show up in scholarly PDFs.
_AGL_BASE = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#",
    "dollar": "$", "percent": "%", "ampersand": "&", "quotesingle": "'",
    "parenleft": "(", "parenright": ")", "asterisk": "*", "plus": "+",
    "comma": ",", "hyphen": "-", "period": ".", "slash": "/",
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "colon": ":", "semicolon": ";", "less": "<", "equal": "=",
    "greater": ">", "question": "?", "at": "@", "bracketleft": "[",
    "backslash": "\\", "bracketright": "]", "asciicircum": "^",
    "underscore": "_", "grave": "`", "braceleft": "{", "bar": "|",
    "braceright": "}", "asciitilde": "~",
    "exclamdown": "¡", "cent": "¢", "sterling": "£", "fraction": "⁄",
    "yen": "¥", "florin": "ƒ", "section": "§", "currency": "¤",
    "quotedblleft": "“", "guillemotleft": "«", "guilsinglleft": "‹",
    "guilsinglright": "›", "fi": "ﬁ", "fl": "ﬂ", "ff": "ﬀ", "ffi": "ﬃ",
    "ffl": "ﬄ", "endash": "–", "dagger": "†", "daggerdbl": "‡",
    "periodcentered": "·", "paragraph": "¶", "bullet": "•",
    "quotesinglbase": "‚", "quotedblbase": "„", "quotedblright": "”",
    "guillemotright": "»", "ellipsis": "…", "perthousand": "‰",
    "questiondown": "¿", "acute": "´", "circumflex": "ˆ", "tilde": "˜",
    "macron": "¯", "breve": "˘", "dotaccent": "˙", "dieresis": "¨",
    "ring": "˚", "cedilla": "¸", "hungarumlaut": "˝", "ogonek": "˛",
    "caron": "ˇ", "emdash": "—", "AE": "Æ", "ordfeminine": "ª",
    "Lslash": "Ł", "Oslash": "Ø", "OE": "Œ", "ordmasculine": "º",
    "ae": "æ", "dotlessi": "ı", "lslash": "ł", "oslash": "ø", "oe": "œ",
    "germandbls": "ß", "trademark": "™", "copyright": "©",
    "registered": "®", "degree": "°", "plusminus": "±",
    "twosuperior": "²", "threesuperior": "³", "mu": "µ", "onesuperior": "¹",
    "onequarter": "¼", "onehalf": "½", "threequarters": "¾",
    "logicalnot": "¬", "brokenbar": "¦", "Eth": "Ð", "eth": "ð",
    "Thorn": "Þ", "thorn": "þ", "divide": "÷", "multiply": "×",
    "minus": "−", "infinity": "∞", "notequal": "≠", "lessequal": "≤",
    "greaterequal": "≥", "partialdiff": "∂", "summation": "∑",
    "product": "∏", "pi": "π", "integral": "∫", "radical": "√",
    "approxequal": "≈", "Delta": "Δ", "Omega": "Ω", "gradient": "∇",
    "element": "∈", "arrowright": "→", "arrowleft": "←", "arrowup": "↑",
    "arrowdown": "↓", "arrowboth": "↔", "arrowdblright": "⇒",
    "arrowdblleft": "⇐", "arrowdblboth": "⇔", "proportional": "∝",
    "angle": "∠", "perpendicular": "⊥", "therefore": "∴", "similar": "∼",
    "congruent": "≅", "equivalence": "≡", "propersubset": "⊂",
    "propersuperset": "⊃", "reflexsubset": "⊆", "reflexsuperset": "⊇",
    "union": "∪", "intersection": "∩", "emptyset": "∅", "logicaland": "∧",
    "logicalor": "∨", "existential": "∃", "universal": "∀",
    "dotmath": "⋅", "circlemultiply": "⊗", "circleplus": "⊕",
    "aleph": "ℵ", "weierstrass": "℘", "Ifraktur": "ℑ", "Rfraktur": "ℜ",
    "prime": "′", "second": "″", "angleleft": "⟨", "angleright": "⟩",
    "lozenge": "◊", "spade": "♠", "club": "♣", "heart": "♥",
    "diamond": "♦", "circlecopyrt": "©", "openbullet": "◦",
    "middot": "·", "nbspace": " ", "sfthyphen": "­",
}
_AGL_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "nu": "ν", "xi": "ξ", "omicron": "ο", "rho": "ρ",
    "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "chi": "χ",
    "psi": "ψ", "omega": "ω", "Alpha": "Α", "Beta": "Β", "Gamma": "Γ",
    "Epsilon": "Ε", "Zeta": "Ζ", "Eta": "Η", "Theta": "Θ", "Iota": "Ι",
    "Kappa": "Κ", "Lambda": "Λ", "Mu": "Μ", "Nu": "Ν", "Xi": "Ξ",
    "Omicron": "Ο", "Pi": "Π", "Rho": "Ρ", "Sigma": "Σ", "Tau": "Τ",
    "Upsilon": "Υ", "Phi": "Φ", "Chi": "Χ", "Psi": "Ψ",
    "theta1": "ϑ", "phi1": "ϕ", "omega1": "ϖ", "sigma1": "ς",
    "Upsilon1": "ϒ", "mu1": "µ",
}
GLYPH_NAMES = {**_AGL_BASE, **_AGL_GREEK}

# Accent glyph names compose with a base letter (e.g. "eacute").
_ACCENTS = {
    "acute": "\u0301", "grave": "\u0300", "circumflex": "\u0302",
    "dieresis": "\u0308", "tilde": "\u0303", "ring": "\u030a",
    "cedilla": "\u0327", "caron": "\u030c", "macron": "\u0304",
    "breve": "\u0306", "ogonek": "\u0328", "dotaccent": "\u0307",
    "hungarumlaut": "\u030b",
}

_WINANSI_HIGH = {
    0x80: "€", 0x82: "‚", 0x83: "ƒ", 0x84: "„", 0x85: "…", 0x86: "†",
    0x87: "‡", 0x88: "ˆ", 0x89: "‰", 0x8A: "Š", 0x8B: "‹", 0x8C: "Œ",
    0x8E: "Ž", 0x91: "‘", 0x92: "’", 0x93: "“", 0x94: "”", 0x95: "•",
    0x96: "–", 0x97: "—", 0x98: "˜", 0x99: "™", 0x9A: "š", 0x9B: "›",
    0x9C: "œ", 0x9E: "ž", 0x9F: "Ÿ",
}


def glyph_to_unicode(name: str) -> str | None:
    """Resolve a PostScript glyph name to text, or None when unknown."""
    if not name:
        return None
    if name in GLYPH_NAMES:
        return GLYPH_NAMES[name]
    if name.startswith("uni") and len(name) >= 7:
        try:
            return "".join(
                chr(int(name[i:i + 4], 16)) for i in range(3, len(name) - 3, 4)
            )
        except ValueError:
            return None
    if name.startswith("u") and 5 <= len(name) <= 7:
        try:
            return chr(int(name[1:], 16))
        except ValueError:
            return None
    if "_" in name:  # ligature convention: f_f_i
        parts = [glyph_to_unicode(part) for part in name.split("_")]
        if all(parts):
            return "".join(parts)
        return None
    # Accented Latin letters: "eacute", "Udieresis".
    for accent, combining in _ACCENTS.items():
        if name.endswith(accent) and len(name) == len(accent) + 1:
            base = name[:1]
            if base.isalpha():
                import unicodedata

                return unicodedata.normalize("NFC", base + combining)
    return None


def _base_encoding(name: str) -> dict[int, str]:
    table = {}
    for code in range(32, 127):
        table[code] = chr(code)
    if name == "WinAnsiEncoding":
        table.update(_WINANSI_HIGH)
    return table


class Font:
    """A decoded font resource."""

    def __init__(self, name: str, dic: dict, doc) -> None:
        self.name = name
        self.doc = doc
        d = doc.resolve(dic) if not isinstance(dic, dict) else dic
        self.dic = d if isinstance(d, dict) else {}
        self.subtype = str(doc.resolve(self.dic.get("Subtype")) or "")
        base_font = str(doc.resolve(self.dic.get("BaseFont")) or "")
        self.base_font = base_font
        self.composite = self.subtype == "Type0"
        self.cmap: dict[int, str] = {}
        self.code_lengths: list[int] = [2] if self.composite else [1]
        self.widths: dict[int, float] = {}
        self.default_width = 0.5
        self.missing_width = 0.5
        self.flags = 0
        self._load()

    # -- loading ---------------------------------------------------------
    def _load(self) -> None:
        doc = self.doc
        self._load_tounicode(doc.resolve(self.dic.get("ToUnicode")))
        descriptor = doc.resolve(self.dic.get("FontDescriptor"))
        if not isinstance(descriptor, dict) and self.composite:
            descendants = doc.resolve(self.dic.get("DescendantFonts"))
            if isinstance(descendants, list) and descendants:
                descendant = doc.resolve(descendants[0])
                if isinstance(descendant, dict):
                    descriptor = doc.resolve(descendant.get("FontDescriptor"))
                    self._load_descendant_widths(descendant)
        if isinstance(descriptor, dict):
            flags = doc.resolve(descriptor.get("Flags"))
            self.flags = int(flags) if isinstance(flags, int) else 0
            missing = doc.resolve(descriptor.get("MissingWidth"))
            if isinstance(missing, (int, float)) and missing:
                self.missing_width = float(missing) / 1000.0
            italic_angle = doc.resolve(descriptor.get("ItalicAngle"))
            if isinstance(italic_angle, (int, float)) and abs(italic_angle) > 0.5:
                self.flags |= 1 << 6
        if not self.composite:
            self._load_simple_widths()
            self._load_encoding()

    def _load_tounicode(self, stream) -> None:
        if not isinstance(stream, Stream):
            return
        try:
            payload = stream.decode().decode("latin-1", "replace")
        except Exception:
            return
        for block in re.findall(r"begincodespacerange(.*?)endcodespacerange", payload, re.S):
            for low, high in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
                self.code_lengths = [max(1, len(low) // 2)]
        for block in re.findall(r"beginbfchar(.*?)endbfchar", payload, re.S):
            for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", block):
                self.cmap[int(src, 16)] = _utf16_be(dst)
        for block in re.findall(r"beginbfrange(.*?)endbfrange", payload, re.S):
            for low, high, rest in re.findall(
                r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])",
                block,
            ):
                start, end = int(low, 16), int(high, 16)
                if end - start > 65535:
                    continue
                if rest.startswith("["):
                    targets = re.findall(r"<([0-9A-Fa-f]*)>", rest)
                    for offset, target in enumerate(targets):
                        if start + offset <= end:
                            self.cmap[start + offset] = _utf16_be(target)
                else:
                    base = _utf16_be(rest[1:-1])
                    if not base:
                        continue
                    for offset in range(end - start + 1):
                        self.cmap[start + offset] = _bump(base, offset)

    def _load_simple_widths(self) -> None:
        doc = self.doc
        first = doc.resolve(self.dic.get("FirstChar"))
        widths = doc.resolve(self.dic.get("Widths"))
        if isinstance(first, int) and isinstance(widths, list):
            for offset, width in enumerate(widths):
                width = doc.resolve(width)
                if isinstance(width, (int, float)):
                    self.widths[first + offset] = float(width) / 1000.0

    def _load_descendant_widths(self, descendant: dict) -> None:
        doc = self.doc
        default = doc.resolve(descendant.get("DW"))
        if isinstance(default, (int, float)):
            self.default_width = float(default) / 1000.0
        entries = doc.resolve(descendant.get("W"))
        if not isinstance(entries, list):
            return
        index = 0
        while index < len(entries):
            head = doc.resolve(entries[index])
            if not isinstance(head, int):
                index += 1
                continue
            if index + 1 < len(entries):
                second = doc.resolve(entries[index + 1])
                if isinstance(second, list):
                    for offset, width in enumerate(second):
                        width = doc.resolve(width)
                        if isinstance(width, (int, float)):
                            self.widths[head + offset] = float(width) / 1000.0
                    index += 2
                    continue
                if index + 2 < len(entries) and isinstance(second, int):
                    width = doc.resolve(entries[index + 2])
                    if isinstance(width, (int, float)):
                        for code in range(head, second + 1):
                            self.widths[code] = float(width) / 1000.0
                    index += 3
                    continue
            index += 1

    def _load_encoding(self) -> None:
        doc = self.doc
        encoding = doc.resolve(self.dic.get("Encoding"))
        table = {}
        base_name = ""
        differences = None
        if isinstance(encoding, Name):
            base_name = str(encoding)
        elif isinstance(encoding, dict):
            base_name = str(doc.resolve(encoding.get("BaseEncoding")) or "")
            differences = doc.resolve(encoding.get("Differences"))
        table.update(_base_encoding(base_name))
        if isinstance(differences, list):
            code = 0
            for item in differences:
                item = doc.resolve(item)
                if isinstance(item, int):
                    code = item
                    continue
                text = glyph_to_unicode(str(item))
                if text is not None:
                    table[code] = text
                code += 1
        self.encoding_table = table

    # -- use -------------------------------------------------------------
    @property
    def bold(self) -> bool:
        if self.flags & (1 << 18):
            return True
        lowered = self.base_font.lower()
        return "bold" in lowered or "black" in lowered or "semibold" in lowered

    @property
    def italic(self) -> bool:
        if self.flags & (1 << 6):
            return True
        lowered = self.base_font.lower()
        return "italic" in lowered or "oblique" in lowered

    def decode(self, data: bytes) -> list[tuple[int, str, float, bool]]:
        """Return ``(code, text, advance_em, guessed)`` per character code."""
        out: list[tuple[int, str, float, bool]] = []
        index = 0
        while index < len(data):
            if self.composite:
                code = int.from_bytes(data[index:index + 2], "big")
                index += 2
            else:
                code = data[index]
                index += 1
            text = self.cmap.get(code)
            guessed = False
            if text is None:
                text = self.encoding_table.get(code)
            if text is None:
                if 32 <= code < 127 and not self.composite:
                    text = chr(code)
                    guessed = True
                elif self.composite:
                    text = ""
                    guessed = True
                else:
                    text = ""
                    guessed = True
            width = self.widths.get(code)
            if width is None:
                width = self.missing_width if self.widths else self.default_width
            out.append((code, text, width, guessed))
        return out


def _utf16_be(hexdigits: str) -> str:
    if not hexdigits:
        return ""
    if len(hexdigits) % 4:
        hexdigits = hexdigits.zfill(len(hexdigits) + (4 - len(hexdigits) % 4))
    try:
        raw = bytes.fromhex(hexdigits)
        return raw.decode("utf-16-be", "ignore")
    except ValueError:
        return ""


def _bump(base: str, offset: int) -> str:
    if not base:
        return ""
    return base[:-1] + chr(ord(base[-1]) + offset)


def build_font(resources: dict, name: str, doc) -> Font:
    fonts = doc.resolve(resources.get("Font")) if isinstance(resources, dict) else None
    if not isinstance(fonts, dict):
        return Font(name, {}, doc)
    entry = fonts.get(name)
    dic = doc.resolve(entry)
    if not isinstance(dic, dict):
        return Font(name, {}, doc)
    return Font(name, dic, doc)
