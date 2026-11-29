"""Table detection and reconstruction.

Two detectors run on every page:

``ruled``
    Uses the vector rules themselves. Horizontal rules give row bands, vertical
    rules give column bands, and the grid is read directly. This is the accurate
    case, including merged cells.

``whitespace``
    For borderless tables: a run of lines that share two or more aligned blank
    gutters. Weaker evidence, so the confidence is reported lower.

Both produce the same structure, with ``rowspan``/``colspan`` kept so a merged
cell is not silently duplicated across the cells it covers.
"""

from __future__ import annotations

import re
import statistics

CAPTION = re.compile(
    r"^\s*(?P<label>Table|TABLE|Tab\.)\s*(?P<number>[0-9]+[A-Za-z]?|[IVX]+)"
    r"\s*(?:[.:|\u2014\u2013-]\s*)?(?P<caption>.*)$"
)
CONTINUED = re.compile(r"\(?\s*(?:cont(?:inued)?\.?|continued)\s*\)?$", re.I)


def _cluster(values: list[float], tolerance: float = 1.6) -> list[float]:
    if not values:
        return []
    ordered = sorted(values)
    groups = [[ordered[0]]]
    for value in ordered[1:]:
        if value - groups[-1][-1] <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [sum(group) / len(group) for group in groups]


def _bands(positions: list[float]) -> list[tuple[float, float]]:
    return [(a, b) for a, b in zip(positions, positions[1:])]


class _Grid:
    """Row/column bands plus the assignment of glyphs to cells."""

    def __init__(self, x_bands, y_bands):
        self.x_bands = x_bands
        self.y_bands = y_bands
        self.cells = [[None for _ in x_bands] for _ in y_bands]

    def add(self, row, col, text, bbox):
        existing = self.cells[row][col]
        if existing is None:
            self.cells[row][col] = {"text": text, "bbox": bbox}
        elif text:
            existing["text"] = (existing["text"] + " " + text).strip()
            x0, y0, x1, y1 = existing["bbox"]
            existing["bbox"] = (min(x0, bbox[0]), min(y0, bbox[1]),
                                max(x1, bbox[2]), max(y1, bbox[3]))


def _column_index(x, x_bands: list[tuple[float, float]]) -> int | None:
    for index, (left, right) in enumerate(x_bands):
        if left - 2.0 <= x <= right + 2.0:
            return index
    if x_bands and x < x_bands[0][0]:
        return 0
    if x_bands and x > x_bands[-1][1]:
        return len(x_bands) - 1
    return None


def _row_index(y, y_bands: list[tuple[float, float]]) -> int | None:
    for index, (top, bottom) in enumerate(y_bands):
        if top - 2.0 <= y <= bottom + 2.0:
            return index
    return None


def _fill_grid(lines, x_bands, y_bands) -> _Grid:
    """Assign cell text by splitting each line into runs at wide gaps.

    Splitting per glyph would fragment a cell whose text crosses a column
    boundary (a colspan cell); splitting the *line* into runs and recording how
    many bands each run touches keeps a merged cell whole.
    """
    grid = _Grid(x_bands, y_bands)
    for line in lines:
        row = _row_index((line.y0 + line.y1) / 2.0, y_bands)
        if row is None:
            continue
        glyphs = sorted(line.glyphs, key=lambda g: g.x0)
        runs: list[list] = [[glyphs[0]]]
        for previous, glyph in zip(glyphs, glyphs[1:]):
            size = max(previous.size, glyph.size) or 8.0
            if glyph.x0 - previous.x1 > max(6.0, 1.2 * size):
                runs.append([glyph])
            else:
                runs[-1].append(glyph)
        for run in runs:
            first_band = _column_index((run[0].x0 + run[0].x1) / 2.0, x_bands)
            last_band = _column_index((run[-1].x0 + run[-1].x1) / 2.0, x_bands)
            if first_band is None or last_band is None:
                continue
            first_band, last_band = min(first_band, last_band), max(first_band, last_band)
            text = re.sub(r"\s+", " ", "".join(g.text for g in run)).strip()
            if not text:
                continue
            bbox = (min(g.x0 for g in run), min(g.y0 for g in run),
                    max(g.x1 for g in run), max(g.y1 for g in run))
            grid.add(row, first_band, text, bbox)
            if last_band > first_band:
                cell = grid.cells[row][first_band]
                cell["colspan"] = max(cell.get("colspan", 1), last_band - first_band + 1)
                for extra in range(first_band + 1, last_band + 1):
                    grid.cells[row][extra] = {"covered_by": (row, first_band)}
    return grid


def _merge_horizontal(grid: _Grid) -> None:
    """Extend a cell over following empty columns it visually spans."""
    for row in range(len(grid.cells)):
        col = 0
        while col < len(grid.cells[row]) - 1:
            cell = grid.cells[row][col]
            if cell is None:
                col += 1
                continue
            span = getattr(cell, "_span", 1)
            x1 = cell["bbox"][2]
            nxt = col + span
            while nxt < len(grid.cells[row]):
                neighbour = grid.cells[row][nxt]
                band_left = grid.x_bands[nxt][0]
                if neighbour is None and x1 > band_left + 1.0:
                    span += 1
                    nxt += 1
                else:
                    break
            cell["colspan"] = span
            for extra in range(col + 1, col + span):
                grid.cells[row][extra] = {"covered_by": (row, col)}
            col += span


def _merge_vertical(grid: _Grid) -> None:
    """A cell taller than its row band covers the row below."""
    for row in range(len(grid.cells) - 1):
        for col in range(len(grid.cells[row])):
            cell = grid.cells[row][col]
            if cell is None or "text" not in cell:
                continue
            if cell.get("colspan", 1) != 1:
                continue
            below = grid.cells[row + 1][col]
            if below is not None and "text" in below:
                continue
            top, bottom = grid.y_bands[row]
            band_top, band_bottom = grid.y_bands[row + 1]
            text_bottom = cell["bbox"][3]
            if text_bottom >= band_top + 0.35 * (band_bottom - band_top):
                cell["rowspan"] = cell.get("rowspan", 1) + 1
                grid.cells[row + 1][col] = {"covered_by": (row, col)}


def _grid_to_rows(grid: _Grid) -> list[list[dict]]:
    rows = []
    for row in grid.cells:
        out = []
        for cell in row:
            if cell is None:
                out.append({"text": "", "colspan": 1, "rowspan": 1, "covered": True})
            elif "covered_by" in cell:
                out.append({"covered": True, "covered_by": cell["covered_by"],
                            "colspan": 1, "rowspan": 1, "text": ""})
            else:
                out.append({
                    "text": cell.get("text", ""),
                    "colspan": cell.get("colspan", 1),
                    "rowspan": cell.get("rowspan", 1),
                    "covered": False,
                    "wrapped": cell.get("wrapped", False),
                })
        rows.append(out)
    return rows


def _rows_to_html(rows: list[list[dict]], header_rows: int) -> str:
    parts = ["<table>"]
    for index, row in enumerate(rows):
        tag = "th" if index < header_rows else "td"
        parts.append("<tr>")
        for cell in row:
            if cell.get("covered"):
                continue
            attrs = ""
            if cell.get("colspan", 1) > 1:
                attrs += f' colspan="{cell["colspan"]}"'
            if cell.get("rowspan", 1) > 1:
                attrs += f' rowspan="{cell["rowspan"]}"'
            text = (cell.get("text") or "").replace("&", "&amp;").replace("<", "&lt;")
            parts.append(f"<{tag}{attrs}>{text}</{tag}>")
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


def _rows_to_markdown(rows: list[list[dict]], header_rows: int) -> str:
    if not rows:
        return ""
    n_cols = len(rows[0])

    def render(row):
        return "| " + " | ".join((c.get("text") or "").replace("|", "\\|")
                                 for c in row) + " |"

    header_index = 0 if header_rows else None
    lines = []
    if header_index is not None:
        lines.append(render(rows[0]))
        lines.append("| " + " | ".join(["---"] * n_cols) + " |")
        body = rows[1:]
    else:
        lines.append("| " + " | ".join(f"c{i + 1}" for i in range(n_cols)) + " |")
        lines.append("| " + " | ".join(["---"] * n_cols) + " |")
        body = rows
    for row in body:
        lines.append(render(row))
    return "\n".join(lines)


def _caption_for(lines, region_bbox) -> dict | None:
    x0, y0, x1, y1 = region_bbox
    best = None
    for line in lines:
        centre = (line.y0 + line.y1) / 2.0
        if y0 - 40 <= centre <= y0 and abs(line.x0 - x0) < 60:
            match = CAPTION.match(line.text)
            if match:
                best = {
                    "label": match.group("label"),
                    "number": match.group("number"),
                    "caption": match.group("caption").strip(),
                    "continued": bool(CONTINUED.search(line.text)),
                    "bbox": [round(line.x0, 1), round(line.y0, 1),
                             round(line.x1, 1), round(line.y1, 1)],
                }
        elif y1 <= centre <= y1 + 40 and abs(line.x0 - x0) < 60:
            match = CAPTION.match(line.text)
            if match and best is None:
                best = {
                    "label": match.group("label"),
                    "number": match.group("number"),
                    "caption": match.group("caption").strip(),
                    "continued": bool(CONTINUED.search(line.text)),
                    "bbox": [round(line.x0, 1), round(line.y0, 1),
                             round(line.x1, 1), round(line.y1, 1)],
                }
    return best


def detect_ruled_tables(page) -> list[dict]:
    rules = page.rules
    horizontal = [r for r in rules if r.horizontal]
    vertical = [r for r in rules if r.vertical]
    if len(horizontal) < 2:
        return []
    y_values = _cluster([(r.y0 + r.y1) / 2.0 for r in horizontal], 2.0)
    if len(y_values) < 2:
        return []
    tables = []
    # Group consecutive horizontal rules that overlap in x.
    ordered = sorted(y_values)
    gaps = [b - a for a, b in zip(ordered, ordered[1:]) if b > a]
    # A rule group is one table; the allowed gap scales with the row pitch
    # instead of the previous hard-coded 90 pt, which merged stacked tables.
    group_gap = max(24.0, 3.2 * (sorted(gaps)[len(gaps) // 2] if gaps else 18.0))
    group = [ordered[0]]
    groups = []
    for value in ordered[1:]:
        if value - group[-1] <= group_gap:
            group.append(value)
        else:
            groups.append(group)
            group = [value]
    groups.append(group)
    for ys in groups:
        if len(ys) < 3:
            continue
        top, bottom = ys[0], ys[-1]
        if bottom - top < 12:
            continue
        region_verticals = [
            r for r in vertical
            if r.y0 <= top + 12 and r.y1 >= bottom - 12
        ]
        x_candidates = _cluster([(r.x0 + r.x1) / 2.0 for r in region_verticals], 2.0)
        in_region = [r for r in horizontal if top - 1 <= (r.y0 + r.y1) / 2.0 <= bottom + 1]
        if x_candidates:
            x0 = min(r.x0 for r in in_region + region_verticals)
            x1 = max(r.x1 for r in in_region + region_verticals)
        else:
            x0 = min(r.x0 for r in in_region)
            x1 = max(r.x1 for r in in_region)
        if x1 - x0 < 40:
            continue
        y_bands = _bands(ys)
        region_lines = [
            line for line in page._lines_for_tables
            if top - 2 <= (line.y0 + line.y1) / 2.0 <= bottom + 2
            and line.x0 >= x0 - 6 and line.x1 <= x1 + 6
        ]
        if not region_lines:
            continue
        if x_candidates:
            xs = sorted(x_candidates)
        else:
            xs = _whitespace_boundaries(region_lines, x0, x1)
        if len(xs) < 3:
            xs = sorted(set([x0, x1]))
        elif xs[0] > x0 + 4:
            xs = [x0] + xs
        if xs[-1] < x1 - 4:
            xs = xs + [x1]
        x_bands = _bands(xs)
        if len(x_bands) < 2:
            # A single-column "table" is almost always a boxed paragraph or a
            # stack of decorative rules; not worth reporting as tabular data.
            continue
        # Chart frames and rounded boxes also produce dense rule grids, but
        # their "columns" are far too narrow to hold text.
        median_col = statistics.median(right - left for left, right in x_bands)
        median_row = statistics.median(bottom - top for top, bottom in y_bands)
        if median_col < 22.0 or median_row < 6.0:
            continue
        grid = _fill_grid(region_lines, x_bands, y_bands)
        filled = sum(1 for row in grid.cells for cell in row if cell and cell.get("text"))
        if filled < 4 or filled < 0.22 * (len(x_bands) * len(y_bands)):
            continue
        # A real table has most rows splitting into several cells. A boxed
        # display formula, or prose framed by rules, fills one cell per row - and
        # used to be reported as a confident table, swallowing the text around it.
        multi_cell_rows = sum(
            1 for row in grid.cells
            if sum(1 for cell in row if cell and cell.get("text")) >= 2
        )
        if multi_cell_rows < 2 or multi_cell_rows < 0.4 * len(grid.cells):
            continue
        column_fill = [
            sum(1 for row in grid.cells if row[col] and row[col].get("text"))
            for col in range(len(x_bands))
        ]
        if sum(1 for count in column_fill if count) < 2:
            continue
        _merge_horizontal(grid)
        _merge_vertical(grid)
        rows = _grid_to_rows(grid)
        header_rows = _detect_header_rows(region_lines, y_bands)
        tables.append({
            "page": page._number,
            "bbox": [round(x0, 1), round(top, 1), round(x1, 1), round(bottom, 1)],
            "n_rows": len(y_bands),
            "n_cols": len(x_bands),
            "row_boundaries": [round(v, 1) for v in ys],
            "col_boundaries": [round(v, 1) for v in xs],
            "header_rows": header_rows,
            "rows": rows,
            "html": _rows_to_html(rows, header_rows),
            "markdown": _rows_to_markdown(rows, header_rows),
            "source": "ruled",
            "confidence": 0.92,
            "caption": _caption_for(page._lines_for_tables,
                                    [x0, top, x1, bottom]),
        })
    return tables


def _detect_header_rows(lines, y_bands) -> int:
    if len(y_bands) < 2:
        return 0
    bold_rows = 0
    for index, (top, bottom) in enumerate(y_bands[:2]):
        row_lines = [l for l in lines if top <= (l.y0 + l.y1) / 2.0 <= bottom]
        if row_lines and all(l.bold for l in row_lines):
            bold_rows = index + 1
        elif row_lines and index == 0:
            continue
    return bold_rows


def _whitespace_boundaries(lines, x0, x1) -> list[float]:
    """Derive column edges from gaps that are blank on every line of a block."""
    if len(lines) < 2:
        return [x0, x1]
    covered = []
    for line in lines:
        for glyph in line.glyphs:
            covered.append((glyph.x0, glyph.x1))
        covered.append((line.x0, line.x1))
    if not covered:
        return [x0, x1]
    covered.sort()
    gaps = []
    reach = covered[0][1]
    for left, right in covered[1:]:
        if left - reach >= 6.0:
            gaps.append((reach, left))
        reach = max(reach, right)
    if not gaps:
        return [x0, x1]
    # Keep only the widest, non-overlapping gaps as column separators.
    gaps.sort(key=lambda g: g[0] - g[1])
    edges = [x0]
    for left, right in gaps:
        edge = (left + right) / 2.0
        if edges[-1] + 8 < edge:
            edges.append(edge)
    if edges[-1] < x1 - 4:
        edges.append(x1)
    return edges


def detect_whitespace_tables(page) -> list[dict]:
    lines = page._lines_for_tables
    if len(lines) < 3:
        return []
    lines = sorted(lines, key=lambda l: l.y0)
    runs = [[lines[0]]]
    for previous, line in zip(lines, lines[1:]):
        if line.y0 - previous.y1 <= 1.2 * max(previous.size, line.size):
            runs[-1].append(line)
        else:
            runs.append([line])
    tables = []
    for run in runs:
        if len(run) < 3:
            continue
        edges = _whitespace_boundaries(run, min(l.x0 for l in run), max(l.x1 for l in run))
        n_cols = len(edges) - 1
        if n_cols < 3:
            continue
        rows = []
        for line in run:
            cells = []
            for left, right in _bands(edges):
                text = "".join(
                    g.text for g in line.glyphs
                    if left - 1 <= (g.x0 + g.x1) / 2.0 <= right + 1
                )
                cells.append({"text": re.sub(r"\s+", " ", text).strip(),
                              "colspan": 1, "rowspan": 1})
            rows.append(cells)
        filled = sum(1 for row in rows for cell in row if cell["text"])
        density = filled / (len(rows) * n_cols)
        if density < 0.55:
            continue
        # A borderless table needs columns that stay populated; code listings
        # and figure labels can align once but not across every row.
        column_fill = [
            sum(1 for row in rows if row[col]["text"]) / len(rows)
            for col in range(n_cols)
        ]
        if sum(1 for value in column_fill if value >= 0.5) < max(2, n_cols - 1):
            continue
        header_rows = 1 if all(l.bold for l in run[:1]) else 0
        tables.append({
            "page": page._number,
            "bbox": [round(min(l.x0 for l in run), 1), round(run[0].y0, 1),
                     round(max(l.x1 for l in run), 1), round(run[-1].y1, 1)],
            "n_rows": len(rows),
            "n_cols": n_cols,
            "row_boundaries": [],
            "col_boundaries": [round(v, 1) for v in edges],
            "header_rows": header_rows,
            "rows": rows,
            "html": _rows_to_html(rows, header_rows),
            "markdown": _rows_to_markdown(rows, header_rows),
            "source": "whitespace",
            "confidence": 0.55,
            "caption": _caption_for(lines, [min(l.x0 for l in run), run[0].y0,
                                            max(l.x1 for l in run), run[-1].y1]),
        })
    return tables


def merge_cross_page(tables: list[dict]) -> list[dict]:
    """Join a table that continues onto the next page with its predecessor."""
    merged: list[dict] = []
    for table in tables:
        previous = merged[-1] if merged else None
        joinable = (
            previous is not None
            and previous["page"] == table["page"] - 1
            and previous["n_cols"] == table["n_cols"]
            and abs(previous["col_boundaries"][0] - table["col_boundaries"][0]) < 12
            and abs(previous["col_boundaries"][-1] - table["col_boundaries"][-1]) < 12
            and (table["bbox"][1] < 140 or (table.get("caption") or {}).get("continued")
                 or not table.get("caption"))
            and "n_rows" in previous
        )
        if joinable and _header_repeats(previous, table):
            # The continuation repeats the header; keeping it would duplicate a
            # row that the reader only sees once.
            skip = table.get("header_rows") or 0
            first_row = [c.get("text", "") for c in previous["rows"][0]]
            while skip < len(table["rows"]):
                candidate = [c.get("text", "") for c in table["rows"][skip]]
                if skip < 1 or candidate == first_row:
                    skip += 1
                    continue
                break
            table["merged_into"] = previous["page"]
            previous.setdefault("continuation_tables", []).append(table)
            captions = previous.setdefault("captions_by_page", {})
            captions.setdefault(previous["page"], previous.get("caption"))
            if table.get("caption"):
                captions[table["page"]] = table["caption"]
            pages = previous.setdefault("row_pages", [previous["page"]] * len(previous["rows"]))
            pages.extend([table["page"]] * len(table["rows"][skip:]))
            previous["rows"].extend(table["rows"][skip:])
            previous["n_rows"] = len(previous["rows"])
            previous["continued_pages"] = previous.get("continued_pages", []) + [table["page"]]
            previous["html"] = _rows_to_html(previous["rows"], previous["header_rows"])
            previous["markdown"] = _rows_to_markdown(previous["rows"], previous["header_rows"])
            previous["confidence"] = min(previous["confidence"], 0.8)
            continue
        merged.append(table)
    return merged


def _header_repeats(previous: dict, table: dict) -> bool:
    """Is ``table`` a continuation of ``previous`` rather than a new table?

    Three outcomes are possible, and the previous version collapsed them into an
    unconditional True, which joined unrelated tables across a page break:

    * the continuation repeats the same header row  -> continuation;
    * the continuation has no header at all          -> continuation;
    * the continuation starts with a different header -> a new table.
    """
    if not previous.get("rows") or not table.get("rows"):
        return False
    previous_header = [_cell_text(cell) for cell in previous["rows"][0]]
    first_row = [_cell_text(cell) for cell in table["rows"][0]]
    if not any(previous_header):
        return False
    if first_row == previous_header:
        return True
    if (table.get("header_rows") or 0) == 0 and first_row != previous_header:
        return True
    return False


def _cell_text(cell) -> str:
    if not isinstance(cell, dict):
        return ""
    return (cell.get("text") or "").strip().lower()


def detect_tables(page) -> list[dict]:
    tables = detect_ruled_tables(page)
    whitespace = detect_whitespace_tables(page)
    # Drop borderless candidates that overlap a ruled table.
    kept = list(tables)
    for candidate in whitespace:
        cx0, cy0, cx1, cy1 = candidate["bbox"]
        area = max(1.0, (cx1 - cx0) * (cy1 - cy0))
        overlap = False
        for table in tables:
            tx0, ty0, tx1, ty1 = table["bbox"]
            ix = min(cx1, tx1) - max(cx0, tx0)
            iy = min(cy1, ty1) - max(cy0, ty0)
            if ix > 0 and iy > 0 and ix * iy > 0.45 * area:
                overlap = True
                break
        if not overlap:
            kept.append(candidate)
    return kept
