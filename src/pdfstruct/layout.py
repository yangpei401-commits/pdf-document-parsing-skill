"""Layout analysis: lines, margins, columns, reading order, paragraphs.

The pipeline is:

1. glyphs -> lines            (vertical overlap + horizontal proximity)
2. margins                   (repeated top/bottom bands across pages)
3. lines + figures -> blocks  (recursive XY-cut with spanning objects as barriers)
4. blocks -> paragraphs      (indent, leading and alignment continuity)

XY-cut is used rather than a global column count because a page can mix a
full-width title, a two-column body and a full-width table. A vertical cut is
only accepted when *no* object spans it, so a full-width element automatically
falls back to a horizontal cut and keeps the reading order faithful.
"""

from __future__ import annotations

import re
import statistics

_SPACE_RE = re.compile(r"^[\s\u00a0\u3000]$")


class Line:
    """A run of glyphs sharing a baseline."""

    __slots__ = ("glyphs", "text", "x0", "y0", "x1", "y1", "size", "bold",
                 "italic", "page", "seq", "spaces_inserted")

    def __init__(self, glyphs, page):
        self.glyphs = glyphs
        self.page = page
        glyphs.sort(key=lambda g: g.x0)
        self.x0 = min(g.x0 for g in glyphs)
        self.y0 = min(g.y0 for g in glyphs)
        self.x1 = max(g.x1 for g in glyphs)
        self.y1 = max(g.y1 for g in glyphs)
        sizes = [g.size for g in glyphs if g.size > 0]
        self.size = statistics.median(sizes) if sizes else 8.0
        self.bold = sum(1 for g in glyphs if g.bold) > len(glyphs) * 0.5
        self.italic = sum(1 for g in glyphs if g.italic) > len(glyphs) * 0.5
        self.seq = min(g.seq for g in glyphs)
        self.text, self.spaces_inserted = join_glyphs(glyphs)

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    def baseline_y(self) -> float:
        sizes = [g.size for g in self.glyphs if g.size > 0]
        size = max(sizes) if sizes else self.size
        return self.y0 + 0.8 * size

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Line p{self.page} y={self.y0:.1f} {self.text[:40]!r}>"


def join_glyphs(glyphs) -> tuple[str, int]:
    """Concatenate glyphs, inserting spaces where the geometry implies one.

    PDF producers often omit space characters entirely and rely on kerning
    offsets instead; without this step "Trace-based Just-in-Time" comes back as
    "Trace-basedJust-in-Time".
    """
    out: list[str] = []
    inserted = 0
    previous = None
    for glyph in glyphs:
        if previous is not None and not _SPACE_RE.match(glyph.text):
            gap = glyph.x0 - previous.x1
            size = max(glyph.size, previous.size) or 1.0
            threshold = 0.16 * size
            # A size change means a super/subscript: a different token. Without a
            # separator "x_t^2" collapses into "xt2" and the structure is lost.
            script_break = (size > 0 and min(glyph.size, previous.size) > 0
                            and abs(glyph.size - previous.size) / size > 0.18)
            if (gap > threshold or script_break) and not _SPACE_RE.match(previous.text):
                out.append(" ")
                inserted += 1
        out.append(glyph.text)
        previous = glyph
    text = "".join(out)
    return re.sub(r"[ \t]{2,}", " ", text).strip(), inserted


def build_lines(glyphs, page: int) -> list[Line]:
    """Group glyphs into lines by baseline, then split at wide gaps.

    The split matters as much as the grouping: glyphs from the left and right
    columns of a page share baselines, and merging them produces lines whose
    text interleaves two columns.
    """
    if not glyphs:
        return []
    ordered = sorted(glyphs, key=lambda g: (round(g.y0, 1), g.x0))
    rows: list[list] = []
    for glyph in ordered:
        placed = False
        for row in reversed(rows[-4:]):  # only nearby rows can match
            anchor = row[-1]
            band = max(0.45 * max(glyph.size, anchor.size), 1.2)
            if abs(glyph.y0 - anchor.y0) <= band:
                row.append(glyph)
                placed = True
                break
        if not placed:
            rows.append([glyph])
    lines: list[Line] = []
    for row in rows:
        for run in _split_runs(row):
            lines.append(Line(run, page))
    return lines


def _split_runs(glyphs: list) -> list[list]:
    """Break a baseline group where the horizontal gap suggests a new cell."""
    glyphs = sorted(glyphs, key=lambda g: g.x0)
    runs: list[list] = [[glyphs[0]]]
    for previous, glyph in zip(glyphs, glyphs[1:]):
        size = max(previous.size, glyph.size) or 10.0
        if glyph.x0 - previous.x1 > max(9.0, 1.2 * size):
            runs.append([glyph])
        else:
            runs[-1].append(glyph)
    return runs


def median_line_gap(lines: list[Line]) -> float:
    if len(lines) < 2:
        return 0.0
    ordered = sorted(lines, key=lambda l: l.y0)
    gaps = [b.y0 - a.y1 for a, b in zip(ordered, ordered[1:]) if b.y0 > a.y1]
    return statistics.median(gaps) if gaps else 0.0


class LayoutBox:
    """An ordered object on the page: a text line or a figure/table region."""

    __slots__ = ("kind", "payload", "x0", "y0", "x1", "y1", "line", "_depth")

    def __init__(self, kind, payload, x0, y0, x1, y1):
        self.kind = kind          # "line" | "image" | "table" | "space"
        self.payload = payload
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.line = payload if kind == "line" else None

    @property
    def width(self):
        return self.x1 - self.x0

    @property
    def height(self):
        return self.y1 - self.y0

    @property
    def center_y(self):
        return (self.y0 + self.y1) / 2

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Box {self.kind} y={self.y0:.0f} x={self.x0:.0f}-{self.x1:.0f}>"


# --------------------------------------------------------------------------
# XY-cut
# --------------------------------------------------------------------------

def _vertical_gutter(boxes, min_gap: float, min_side: float):
    """Widest x-range crossed by no box, with enough content on both sides."""
    if not boxes:
        return None
    intervals = sorted((b.x0, b.x1) for b in boxes)
    best = None
    reach = intervals[0][1]
    for left, right in intervals[1:]:
        if left - reach >= min_gap:
            candidate = (reach + left) / 2.0
            # Count against the candidate split, not against `reach`: a wide
            # box that spans the gutter must not be counted on the left.
            left_count = sum(1 for b in boxes if b.x1 <= candidate)
            right_count = sum(1 for b in boxes if b.x0 >= candidate)
            if left_count >= 1 and right_count >= 1 and min(left_count, right_count) >= min_side:
                score = left - reach
                if best is None or score > best[2]:
                    best = (candidate, (reach, left), score)
        reach = max(reach, right)
    if best is None:
        return None
    split_at = best[0]
    left_boxes = [b for b in boxes if b.x1 <= split_at]
    right_boxes = [b for b in boxes if b.x0 >= split_at]
    if not left_boxes or not right_boxes:
        return None
    return split_at, left_boxes, right_boxes


def _horizontal_gap(boxes, min_gap: float):
    """Largest y-gap that no box spans, i.e. a clean horizontal cut."""
    if len(boxes) < 2:
        return None
    ordered = sorted(boxes, key=lambda b: b.y0)
    best = None
    reach = ordered[0].y1
    for box in ordered[1:]:
        gap = box.y0 - reach
        if gap >= min_gap and gap > (best[2] if best else 0):
            best = (reach + gap / 2, gap, gap)
        reach = max(reach, box.y1)
    if best is None:
        return None
    cut = best[0]
    top = [b for b in boxes if b.y1 <= cut]
    bottom = [b for b in boxes if b.y0 >= cut]
    if not top or not bottom:
        return None
    return cut, top, bottom


def xy_cut(boxes, gap_floor: float = 8.0, depth: int = 0) -> list[LayoutBox]:
    """Order boxes into reading order by recursive XY-cut."""
    if depth > 24 or len(boxes) <= 1:
        return sorted(boxes, key=lambda b: (b.y0, b.x0))
    boxes = list(boxes)
    height = max(b.y1 for b in boxes) - min(b.y0 for b in boxes)
    width = max(b.x1 for b in boxes) - min(b.x0 for b in boxes)
    min_side = max(1, int(len(boxes) * 0.12))
    vertical = _vertical_gutter(boxes, min_gap=max(gap_floor, 0.005 * width), min_side=min_side)
    if vertical is not None:
        split_at, left, right = vertical
        # A real column break usually puts a comparable amount of content on
        # both sides; a thin floating element is better handled row by row.
        if min(len(left), len(right)) >= max(2, int(len(boxes) * 0.15)):
            return xy_cut(left, gap_floor, depth + 1) + xy_cut(right, gap_floor, depth + 1)
    gap = max(gap_floor, 0.012 * height, 1.35 * _median_height(boxes))
    horizontal = _horizontal_gap(boxes, min_gap=gap)
    if horizontal is not None:
        cut, top, bottom = horizontal
        return xy_cut(top, gap_floor, depth + 1) + xy_cut(bottom, gap_floor, depth + 1)
    return sorted(boxes, key=lambda b: (round(b.y0, 1), b.x0))


def _median_height(boxes) -> float:
    heights = [b.height for b in boxes if b.height > 0]
    return statistics.median(heights) if heights else 10.0


# --------------------------------------------------------------------------
# margins
# --------------------------------------------------------------------------

_NUMBERING = re.compile(r"^[\s\-–—]*\d{1,4}[\s\-–—]*$")
_ROMAN = re.compile(r"^[\s\-–—]*[ivxlcdm]{1,7}[\s\-–—]*$", re.I)


def _normalise_band_text(text: str) -> str:
    text = re.sub(r"\d+", "#", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def detect_margins(pages_lines: list[list[Line]], heights: list[float],
                   band: float = 0.10) -> tuple[set, set, dict]:
    """Find running headers/footers and page numbers.

    A band is a margin when the same normalised string recurs in the top or
    bottom strip on at least half the pages (and on at least two pages).
    """
    top_counter: dict[str, int] = {}
    bottom_counter: dict[str, int] = {}
    for lines, height in zip(pages_lines, heights):
        seen_top, seen_bottom = set(), set()
        for line in lines:
            key = _normalise_band_text(line.text)
            if not key:
                continue
            if line.y1 <= band * height:
                seen_top.add(key)
            elif line.y0 >= (1.0 - band) * height:
                seen_bottom.add(key)
        for key in seen_top:
            top_counter[key] = top_counter.get(key, 0) + 1
        for key in seen_bottom:
            bottom_counter[key] = bottom_counter.get(key, 0) + 1
    page_count = max(1, len(pages_lines))
    threshold = max(2, int(page_count * 0.5))
    headers = {k for k, v in top_counter.items() if v >= threshold and len(k) > 1}
    footers = {k for k, v in bottom_counter.items() if v >= threshold and len(k) > 1}

    page_numbers: dict[int, str] = {}
    for page_index, (lines, height) in enumerate(zip(pages_lines, heights)):
        for line in lines:
            text = line.text.strip()
            if line.y1 <= band * height or line.y0 >= (1.0 - band) * height:
                if _NUMBERING.match(text) or _ROMAN.match(text):
                    page_numbers[page_index] = text
                    break
    margin_info = {
        "header_patterns": sorted(headers),
        "footer_patterns": sorted(footers),
        "printed_page_numbers": {str(k): v for k, v in page_numbers.items()},
    }
    return headers, footers, margin_info


def is_margin_line(line: Line, height: float, headers: set, footers: set,
                   band: float = 0.10) -> str | None:
    """Return 'header'/'footer' when the line belongs to a running margin."""
    key = _normalise_band_text(line.text)
    if line.y1 <= band * height and key in headers:
        return "header"
    if line.y0 >= (1.0 - band) * height and key in footers:
        return "footer"
    return None


# --------------------------------------------------------------------------
# paragraphs
# --------------------------------------------------------------------------

_SENTENCE_END = re.compile(r"[.!?:;]\s*$")


def paragraphize(lines: list[Line]) -> list[dict]:
    """Merge lines into paragraphs within one column-ish run of text.

    The reference edges come from the block, not from the previous line: in a
    justified column every line but the first sits on the left margin, so
    comparing line-to-line would split after any indented line.
    """
    if not lines:
        return []
    left_edge = min(line.x0 for line in lines)
    # A robust right edge: one long URL or an unusually wide line must not
    # redefine the column, or every other line counts as "short" and the
    # paragraph splits after each one.
    xs = sorted(line.x1 for line in lines)
    right_edge = xs[int(0.8 * (len(xs) - 1))]
    paragraphs: list[dict] = []
    current: list[Line] = [lines[0]]
    for previous, line in zip(lines, lines[1:]):
        size = max(previous.size, line.size, 1.0)
        same_size = abs(line.size - previous.size) <= max(0.6, 0.08 * previous.size)
        gap = line.y0 - previous.y1
        leading_ok = gap <= max(1.1 * size, 0.55 * previous.height + 3.0)
        indented = line.x0 > left_edge + max(0.55 * size, 4.0)
        previous_short = previous.x1 < right_edge - max(1.5 * size, 12.0)
        started_new = (not same_size) or (not leading_ok) or indented or previous_short
        if started_new:
            paragraphs.append(_make_paragraph(current))
            current = [line]
        else:
            current.append(line)
    paragraphs.append(_make_paragraph(current))
    return [p for p in paragraphs if p["text"]]


CJK_RANGES = (
    (0x2E80, 0x2FFF), (0x3040, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF), (0xFF00, 0xFFEF), (0x20000, 0x2FA1F),
)


def is_cjk(char: str) -> bool:
    if not char:
        return False
    code = ord(char)
    return any(low <= code <= high for low, high in CJK_RANGES)


def _cjk_join(left: str, right: str) -> bool:
    """True when two text pieces should be joined without a space."""
    return bool(left) and bool(right) and is_cjk(left[-1]) and is_cjk(right[0])


def _make_paragraph(lines: list[Line]) -> dict:
    text_parts: list[str] = []
    dehyphenated = 0
    for index, line in enumerate(lines):
        part = line.text
        if index > 0 and text_parts:
            previous = text_parts[-1]
            if previous.endswith("-") and part[:1].islower():
                text_parts[-1] = previous[:-1]
                dehyphenated += 1
        text_parts.append(part)
    text = ""
    for index, part in enumerate(text_parts):
        if index == 0:
            text = part
        elif text.endswith("-"):
            text = text + part
        elif _cjk_join(text, part):
            # Chinese and Japanese wrap without a space at the boundary; joining
            # with one corrupts every multi-line CJK paragraph.
            text = text + part
        else:
            text = text + " " + part
    sizes = [line.size for line in lines]
    return {
        "text": text,
        "lines": lines,
        "x0": min(l.x0 for l in lines),
        "y0": min(l.y0 for l in lines),
        "x1": max(l.x1 for l in lines),
        "y1": max(l.y1 for l in lines),
        "size": statistics.median(sizes) if sizes else 0.0,
        "bold": sum(1 for l in lines if l.bold) > len(lines) * 0.5,
        "italic": sum(1 for l in lines if l.italic) > len(lines) * 0.5,
        "line_count": len(lines),
        "dehyphenated": dehyphenated,
        "spaces_inserted": sum(l.spaces_inserted for l in lines),
        "first_line_indent": lines[0].x0,
        "left": min(l.x0 for l in lines),
        "right": max(l.x1 for l in lines),
    }


def column_count(boxes) -> int:
    """How many text columns the boxes occupy (1, 2 or 3+)."""
    return len(column_boxes(boxes))


def column_boxes(boxes, min_gap: float = 8.0, depth: int = 0) -> list[tuple[float, float]]:
    """Return the x-range of each column, left to right."""
    if not boxes:
        return []
    x0 = min(b.x0 for b in boxes)
    x1 = max(b.x1 for b in boxes)
    if depth >= 3:
        return [(x0, x1)]
    found = _vertical_gutter(boxes, min_gap=min_gap, min_side=max(2, int(len(boxes) * 0.15)))
    if found is None:
        return [(x0, x1)]
    _, left, right = found
    return (column_boxes(left, min_gap, depth + 1)
            + column_boxes(right, min_gap, depth + 1))
