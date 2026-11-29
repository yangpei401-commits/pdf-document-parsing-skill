"""Display-formula detection and symbol preservation.

Scope is deliberately structural, not semantic: the goal is to keep a formula
block identifiable, numbered and character-faithful (Greek, operators,
sub/superscripts) so a later reader or model can interpret it. Generating real
LaTeX needs a full math parser, so ``latex_guess`` is a best-effort rendering
flagged with its confidence.
"""

from __future__ import annotations

import re

SYMBOLS = set("∑∫√≤≥±×÷∞π≈∂∇∈∉→←↑↓⇒⇔⊂⊃⊆⊇∪∩∅∧∨∀∃∴∵∝≡∼≅≠⋅·°µμλσθφψωαβγδεξηρτχΔΩΛΣΠΘΦΨ")
GREEK = set("αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ")

_LATEX = {
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta",
    "ε": r"\epsilon", "ζ": r"\zeta", "η": r"\eta", "θ": r"\theta",
    "ι": r"\iota", "κ": r"\kappa", "λ": r"\lambda", "μ": r"\mu",
    "ν": r"\nu", "ξ": r"\xi", "π": r"\pi", "ρ": r"\rho", "σ": r"\sigma",
    "τ": r"\tau", "υ": r"\upsilon", "φ": r"\phi", "χ": r"\chi",
    "ψ": r"\psi", "ω": r"\omega", "Γ": r"\Gamma", "Δ": r"\Delta",
    "Θ": r"\Theta", "Λ": r"\Lambda", "Ξ": r"\Xi", "Π": r"\Pi",
    "Σ": r"\Sigma", "Φ": r"\Phi", "Ψ": r"\Psi", "Ω": r"\Omega",
    "∑": r"\sum", "∫": r"\int", "√": r"\sqrt", "≤": r"\leq", "≥": r"\geq",
    "±": r"\pm", "×": r"\times", "÷": r"\div", "∞": r"\infty",
    "≈": r"\approx", "∂": r"\partial", "∇": r"\nabla", "∈": r"\in",
    "→": r"\rightarrow", "←": r"\leftarrow", "⇒": r"\Rightarrow",
    "⇔": r"\Leftrightarrow", "∝": r"\propto", "≡": r"\equiv",
    "≠": r"\neq", "⋅": r"\cdot", "·": r"\cdot", "⊂": r"\subset",
    "⊃": r"\supset", "∪": r"\cup", "∩": r"\cap", "∅": r"\emptyset",
    "∀": r"\forall", "∃": r"\exists",
}

SUPERSCRIPT = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶",
    "7": "⁷", "8": "⁸", "9": "⁹", "+": "⁺", "-": "⁻", "=": "⁼", "(": "⁽",
    ")": "⁾", "n": "ⁿ", "i": "ⁱ",
}
SUBSCRIPT = {
    "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆",
    "7": "₇", "8": "₈", "9": "₉", "+": "₊", "-": "₋", "=": "₌", "(": "₍",
    ")": "₎", "a": "ₐ", "e": "ₑ", "o": "ₒ", "x": "ₓ",
}

NUMBER_SUFFIX = re.compile(r"\((\d{1,3}[a-z]?)\)\s*$")
EQUATION_LEAD = re.compile(r"^\s*(?:Equation|Eq\.)\s*\(?(\d+)\)?", re.I)


def _math_density(text: str) -> float:
    if not text:
        return 0.0
    hits = sum(1 for ch in text if ch in SYMBOLS or ch in GREEK)
    return hits / max(1, len(text))


def _column_bounds(line, column_box):
    if column_box:
        return column_box
    return (line.x0, line.x1)


def _script_runs(line) -> list[tuple[str, str]]:
    """Split a line into (kind, text) runs: base / superscript / subscript."""
    runs: list[tuple[str, list[str]]] = []
    baseline_sizes = [g.size for g in line.glyphs if g.size > 0]
    if not baseline_sizes:
        return []
    reference = max(set(baseline_sizes), key=baseline_sizes.count)
    for glyph in line.glyphs:
        small = glyph.size < reference * 0.82
        if not small:
            kind = "base"
        else:
            offset = glyph.baseline - line.y1
            kind = "super" if offset < -0.1 * reference else (
                "sub" if offset > 0.12 * reference else "base")
        if runs and runs[-1][0] == kind:
            runs[-1][1].append(glyph.text)
        else:
            runs.append((kind, [glyph.text]))
    return [(kind, "".join(chars)) for kind, chars in runs]


def _to_latex(runs) -> str:
    parts = []
    for kind, text in runs:
        rendered = "".join(_LATEX.get(ch, ch) for ch in text)
        if kind == "super":
            parts.append("^{" + rendered + "}")
        elif kind == "sub":
            parts.append("_{" + rendered + "}")
        else:
            parts.append(rendered)
    return "".join(parts)


def _to_unicode_scripts(runs) -> str:
    """Linearise a formula, separating script runs from their base.

    "x" with a subscript "t" and a superscript "2" becomes "x t 2" rather than
    "xt2": the script is a different token, and a reader (or a downstream tool)
    that sees "xt2" has lost the structure the formula was drawn with.
    """
    out = []
    previous_kind = None
    for kind, text in runs:
        if kind == "super":
            chunk = "".join(SUPERSCRIPT.get(ch, ch) for ch in text)
        elif kind == "sub":
            chunk = "".join(SUBSCRIPT.get(ch, ch) for ch in text)
        else:
            chunk = text
        if previous_kind is not None and kind != previous_kind and out:
            out.append(" ")
        out.append(chunk)
        previous_kind = kind
    return "".join(out)


def detect_formulas(lines, column_boxes: list[tuple], body_size: float) -> list[dict]:
    """Find display formulas among a column's lines."""
    formulas = []
    for line in lines:
        text = line.text.strip()
        if not text or len(text) > 160:
            continue
        density = _math_density(text)
        suffix = NUMBER_SUFFIX.search(text)
        column = _column_for(line, column_boxes)
        centred = False
        if column:
            left, right = column
            span = max(1.0, right - left)
            line_centre = (line.x0 + line.x1) / 2.0
            column_centre = (left + right) / 2.0
            centred = abs(line_centre - column_centre) < 0.14 * span
        has_number = bool(suffix) and line.x1 > (column[1] - 40 if column else line.x1 - 40)
        if density < 0.06 and not (has_number and density >= 0.01):
            continue
        if not (centred or has_number or density > 0.18):
            continue
        runs = _script_runs(line)
        formulas.append({
            "page": line.page,
            "bbox": [round(line.x0, 1), round(line.y0, 1),
                     round(line.x1, 1), round(line.y1, 1)],
            "number": suffix.group(1) if suffix else None,
            "text": _to_unicode_scripts(runs),
            "raw_text": line.text,
            "latex_guess": _to_latex(runs),
            "symbol_density": round(density, 3),
            "confidence": round(min(0.95, 0.45 + density + (0.25 if centred else 0) +
                                    (0.15 if has_number else 0)), 3),
            "has_sub_or_superscript": any(kind != "base" for kind, _ in runs),
            "contains_greek": any(ch in GREEK for ch in line.text),
        })
    return formulas


def _column_for(line, column_boxes):
    for box in column_boxes:
        left, right = box
        if line.x0 >= left - 8 and line.x1 <= right + 8:
            return box
    return column_boxes[0] if column_boxes else None
