"""Section-structure recovery: headings, hierarchy, abstract and references.

Heading detection is deliberately conservative: a false heading corrupts the
document outline that everything downstream depends on, so a paragraph has to
clear a size/bold test *and* look like a heading typographically. Unnumbered
headings are assigned a level from their font size rank rather than guessed from
their wording.
"""

from __future__ import annotations

import re
import statistics

# "2 Method" and the Chinese "2方法" are the same heading: Chinese typesetting
# often omits the space, so a CJK character directly after the number counts.
NUMBERED = re.compile(
    r"^(?P<num>\d{1,2}(?:\.\d{1,2}){0,3})\.?(?:\s+|(?=[\u3400-\u9fff]))(?P<title>\S.*)$")
ROMAN = re.compile(r"^(?P<num>[IVX]{1,5})\.\s+(?P<title>\S.*)$")
LETTER = re.compile(r"^(?P<num>[A-Z])\.\s+(?P<title>\S.*)$")
APPENDIX = re.compile(r"^(?:Appendix|APPENDIX)\s*(?P<num>[A-Z0-9]*)\.?\s*(?P<title>.*)$")

NAMED = {
    "abstract": 1,
    "introduction": 1,
    "related work": 1,
    "background": 1,
    "motivation": 1,
    "method": 1,
    "methods": 1,
    "approach": 1,
    "implementation": 1,
    "evaluation": 1,
    "experiments": 1,
    "experimental setup": 1,
    "results": 1,
    "results and discussion": 1,
    "discussion": 1,
    "threats to validity": 1,
    "limitations": 1,
    "conclusion": 1,
    "conclusions": 1,
    "future work": 1,
    "acknowledgments": 1,
    "acknowledgements": 1,
    "acknowledgment": 1,
    "references": 1,
    "bibliography": 1,
    # Chinese papers: the same nine sections, written in Chinese.
    "摘要": 1, "引言": 1, "绪论": 1, "前言": 1, "概述": 1,
    "相关工作": 1, "研究现状": 1, "背景": 1, "方法": 1, "实验": 1,
    "结果": 1, "讨论": 1, "结论": 1, "总结": 1, "展望": 1,
    "致谢": 1, "参考文献": 1, "附录": 1,
}
BACK_MATTER = {"references", "bibliography", "acknowledgments", "acknowledgements",
               "acknowledgment", "appendix", "supplementary material",
               "参考文献", "致谢", "附录"}


def _normalise(text: str) -> str:
    text = text.replace("\u00ad", "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _body_size(paragraphs: list[dict]) -> float:
    sizes = []
    for paragraph in paragraphs:
        sizes.extend([paragraph["size"]] * max(1, len(paragraph["text"]) // 40))
    return statistics.median(sizes) if sizes else 10.0


_CAPTION_LEAD = re.compile(r"^\s*(?:Table|TABLE|Figure|FIGURE|Fig\.)\s*\d", re.I)


def _number_match(text: str):
    match = NUMBERED.match(text)
    if match:
        return match
    return ROMAN.match(text) or LETTER.match(text) or APPENDIX.match(text)


def _remember_number(number: str, store: dict) -> None:
    """Record the last seen index per prefix, so the next one can be checked."""
    parts = [int(part) for part in number.split(".") if part.isdigit()]
    if not parts:
        return
    store["first"] = parts[0]
    store.setdefault("seen", set()).add(number)
    for depth in range(1, len(parts)):
        store[".".join(str(p) for p in parts[:depth])] = parts[depth]


def _plausible_number(number: str, store: dict) -> bool:
    """Can ``number`` follow the headings already accepted?

    Section numbers increase, they do not jump by more than a few, a child starts
    at 1, and a number never repeats. This is what rejects "35 cycles. Native
    traces take about 9 cycles" without needing to know the paper.
    """
    parts = [int(part) for part in number.split(".") if part.isdigit()]
    if not parts or len(number) > 8:
        return False
    if number in store.get("seen", set()):
        return False
    first = parts[0]
    last_first = store.get("first")
    if last_first is None:
        if first > 12:
            return False
    elif first < last_first or first > last_first + 3:
        return False
    for depth in range(1, len(parts)):
        value = parts[depth]
        prefix = ".".join(str(p) for p in parts[:depth])
        previous = store.get(prefix)
        if value < 1:
            return False
        if previous is None:
            if value > 2:
                return False
        elif value < previous or value > previous + 4:
            return False
    return True


def _looks_like_heading(paragraph: dict, body: float) -> bool:
    if paragraph.get("role") in ("title", "authors"):
        return False
    raw = _normalise(paragraph["text"])
    if not raw or len(raw) > 120:
        return False
    words = raw.split()
    if len(words) > 14:
        return False
    # Reject code listings and symbol soup: a heading is mostly letters.
    letters = sum(1 for ch in raw if ch.isalpha())
    numbered_early = _number_match(raw) is not None
    if letters < 0.55 * len(raw) and not numbered_early:
        return False
    # "1引言" is one word with a digit in it; the ratio guard that rejects symbol
    # soup must not be applied to a numbered heading.
    if len(words) == 1 and letters < 0.8 * len(raw) and not numbered_early:
        return False
    text = raw
    if text.endswith((".", ",", ";")) and not text.endswith("..."):
        # "2. Related Work." is rare; a trailing full stop usually means prose.
        if not NUMBERED.match(text) and not ROMAN.match(text):
            return False
    bigger = paragraph["size"] >= body * 1.06
    bold = paragraph["bold"]
    named = text.lower().rstrip(":") in NAMED
    numbered = _number_match(text) is not None

    if numbered:
        # A numbered sentence is the classic false positive: "35 cycles. Native
        # traces take about 9 cycles" sitting mid-paragraph. Real headings are
        # one line, carry no sentence break, and are not captions. Only the part
        # *after* the number is examined: "1. Introduction" legitimately contains
        # a full stop as part of its own numbering.
        if paragraph.get("line_count", 1) != 1:
            return False
        bbox = paragraph.get("bbox") or [0, 0, 0, 0]
        if bbox[3] - bbox[1] > 3.2 * paragraph["size"]:
            # A "heading" several lines tall is a merged paragraph whose text
            # happens to start with a number (a reference list, typically).
            return False
        match = _number_match(text)
        tail = match.group("title") if match and "title" in match.groupdict() else text
        if ". " in tail or "; " in tail:
            return False
        if _CAPTION_LEAD.match(tail):
            return False
        tail_words = tail.split()
        if len(tail_words) > 12:
            return False
        # "1年" / "3个" are running text, not sections: a numbered heading whose
        # title is a single CJK character is almost always a quantity.
        if len(tail) == 1 and "\u3400" <= tail <= "\u9fff":
            return False
        if len(tail_words) >= 5 and \
                sum(1 for w in tail_words if w[:1].islower()) > 0.6 * len(tail_words):
            return False

    if named or numbered:
        if bigger or bold or paragraph["size"] >= body * 0.98:
            return True
    return bool(bigger and bold) or bool(bigger and len(words) <= 10)


def detect_sections(paragraphs: list[dict]) -> tuple[list[dict], dict]:
    """Assign heading levels and paths.

    Returns ``(paragraphs, info)`` where each paragraph gains ``role``
    (``heading``/``body``), ``level`` and ``section_path``.
    """
    body = _body_size(paragraphs)
    headings = []
    for index, paragraph in enumerate(paragraphs):
        if _looks_like_heading(paragraph, body):
            headings.append(index)
    # Unnumbered headings take a level from their size rank. Numbered headings
    # are excluded from the ranking: their size carries no depth information, and
    # including them let an unnumbered heading inherit the level of whatever
    # numbered heading happened to share its font size.
    unnumbered: list[float] = []
    for index in headings:
        text = _normalise(paragraphs[index]["text"])
        if (NUMBERED.match(text) or ROMAN.match(text) or LETTER.match(text)
                or APPENDIX.match(text)):
            continue
        unnumbered.append(paragraphs[index]["size"])
    clusters: list[float] = []
    for size in sorted(unnumbered, reverse=True):
        if not clusters or abs(clusters[-1] - size) > 0.6:
            clusters.append(size)
    size_level = {round(size, 1): min(6, rank + 1) for rank, size in enumerate(clusters)}

    def level_for_size(size: float) -> int:
        for cluster_size, level in size_level.items():
            if abs(cluster_size - size) <= 0.6:
                return level
        return 2
    stack: list[tuple[int, str]] = []
    last_numbers: dict = {}
    current_back_matter = False
    seen_abstract = False
    for index, paragraph in enumerate(paragraphs):
        paragraph.setdefault("role", "body")
        paragraph["level"] = 0
        paragraph["section_path"] = " > ".join(title for _, title in stack)
        paragraph["in_back_matter"] = current_back_matter
        if index not in headings:
            continue
        text = _normalise(paragraph["text"])
        lower = text.lower().rstrip(":")
        level = None
        number = ""
        candidate = _number_match(text)
        if candidate is not None:
            candidate_number = candidate.group("num")
            if not _plausible_number(candidate_number, last_numbers):
                paragraph["role"] = "body"
                paragraph["rejected_as_heading"] = "number_out_of_sequence"
                continue
        match = NUMBERED.match(text)
        if match:
            number = match.group("num")
            level = min(6, number.count(".") + 1)
        elif ROMAN.match(text):
            number = ROMAN.match(text).group("num")
            level = 1
        elif LETTER.match(text):
            number = LETTER.match(text).group("num")
            level = 2
        elif lower in NAMED:
            level = 1
        else:
            level = level_for_size(paragraph["size"])
        if lower in BACK_MATTER or lower.startswith("appendix"):
            current_back_matter = True
            paragraph["in_back_matter"] = True
            if lower in ("references", "bibliography"):
                level = 1
        if lower == "abstract":
            seen_abstract = True
            paragraph["role"] = "heading"
            paragraph["level"] = 1
            paragraph["section_number"] = ""
            stack = [(1, text)]
        else:
            paragraph["role"] = "heading"
            paragraph["level"] = level
            paragraph["section_number"] = number
            if number:
                _remember_number(number, last_numbers)
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
        paragraph["section_path"] = " > ".join(title for _, title in stack[:-1])
        paragraph["section_title"] = text
    info = {
        "body_size_pt": round(body, 2),
        "heading_count": len(headings),
        "has_abstract": seen_abstract,
        "heading_size_levels": {str(k): v for k, v in size_level.items()},
    }
    return paragraphs, info


def outline(paragraphs: list[dict]) -> list[dict]:
    """Flat outline of headings with their page and level."""
    return [
        {
            "title": paragraph.get("section_title") or _normalise(paragraph["text"]),
            "level": paragraph.get("level", 1),
            "number": paragraph.get("section_number", ""),
            "page": paragraph.get("page"),
            "bbox": paragraph.get("bbox"),
        }
        for paragraph in paragraphs
        if paragraph.get("role") == "heading"
    ]
