"""Output-contract handling: ``/input/case.json`` in, ``/app/output/result.json`` out.

The evaluation cases declare an ``output_contract`` and the grader checks the
fields it names. So the contract, not this package, decides what the answer looks
like. This module resolves every requested field from the parsed document, and
where a field needs judgement rather than extraction (a translation, a
free-form answer) it says so explicitly instead of inventing a value:

* ``fields``      — keys exactly as the contract named them, filled where the
                    document supports a deterministic answer.
* ``unresolved``  — one entry per field that needs reasoning, with the evidence
                    location the agent should read next.
* ``structure``   — the full parse, anchored by page and bbox.

Nothing is silently dropped: a field is either filled, or listed as unresolved
with a reason.
"""

from __future__ import annotations

import json
import os
import re

ALIASES = {
    "title": ["title", "paper_title", "papertitle", "document_title", "doc_title", "name"],
    "authors": ["authors", "author", "author_list", "creators", "byline"],
    "affiliations": ["affiliations", "affiliation", "institutions", "organizations"],
    "abstract": ["abstract", "summary", "abstract_text"],
    "keywords": ["keywords", "keyword", "key_terms", "index_terms"],
    "sections": ["sections", "section", "section_list", "headings", "heading",
                 "section_titles", "structure", "outline", "table_of_contents", "toc"],
    "full_text": ["text", "full_text", "body", "body_text", "content", "plain_text",
                  "raw_text", "document_text", "paper_text"],
    "tables": ["tables", "table", "table_data", "table_list", "tabular"],
    "figures": ["figures", "figure", "images", "image", "figure_list",
                "figures_and_captions", "figure_captions", "captions"],
    "formulas": ["formulas", "formula", "equations", "equation", "equation_list", "math"],
    "references": ["references", "reference", "bibliography", "citations",
                   "citation_list", "works_cited"],
    "footnotes": ["footnotes", "footnote", "notes"],
    "page_count": ["page_count", "num_pages", "n_pages", "pages", "page_number", "pagecount"],
    "metadata": ["metadata", "meta", "info", "document_info", "properties"],
    "doi": ["doi", "digital_object_identifier"],
    "year": ["year", "publication_year", "pub_year"],
    "language": ["language", "lang"],
    "columns": ["columns", "column_count", "layout_columns"],
    "table_columns": ["table_columns", "table_cols", "max_table_columns"],
    "reading_order": ["reading_order", "order", "block_order"],
}

TEXTUAL = {"full_text", "abstract"}


def normalise_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def resolve_field(name: str) -> str | None:
    """Map a contract field name onto a canonical field.

    Rules, in order:

    1. exact alias match wins;
    2. otherwise an alias whose tokens all appear in the key, where the extra
       tokens are *modifiers* ("table_rows", "tables_markdown");
    3. a name whose extra token is another field's alias is refused, because
       "author_year" could plausibly mean either field - better to report it as
       unresolved than to silently pick one.
    """
    key = normalise_key(name)
    key_tokens = [token for token in key.split("_") if token]
    for canonical, aliases in ALIASES.items():
        if key in aliases:
            return canonical
    alias_owner: dict[str, str] = {}
    for canonical, aliases in ALIASES.items():
        for alias in aliases:
            alias_owner[alias] = canonical
    best = None
    best_score = 0.0
    for canonical, aliases in ALIASES.items():
        for alias in aliases:
            alias_tokens = [token for token in alias.split("_") if token]
            if not alias_tokens or not all(token in key_tokens for token in alias_tokens):
                continue
            extra = [token for token in key_tokens if token not in alias_tokens]
            collides = any(alias_owner.get(token, canonical) != canonical for token in extra)
            if collides:
                continue
            score = len(alias_tokens) / len(key_tokens)
            if score > best_score:
                best, best_score = canonical, score
    return best


RESULT_SCHEMA_VERSION = "pdfstruct-result/1"

TYPE_CHECKS = {
    "string": (str,),
    "text": (str,),
    "integer": (int,),
    "int": (int,),
    "number": (int, float),
    "float": (int, float),
    "list": (list,),
    "array": (list,),
    "object": (dict,),
    "dict": (dict,),
    "boolean": (bool,),
    "bool": (bool,),
}


def extract_contract_types(case: dict) -> dict[str, str]:
    """Optional field -> type declarations from the case, if it has any."""
    contract = case.get("output_contract")
    if isinstance(contract, dict) and "fields" not in contract:
        declared = {}
        for name, spec in contract.items():
            if isinstance(spec, str) and spec.strip().lower() in TYPE_CHECKS:
                declared[str(name)] = spec.strip().lower()
            elif isinstance(spec, dict) and isinstance(spec.get("type"), str):
                declared[str(name)] = spec["type"].strip().lower()
        return declared
    return {}


def type_matches(value, declared: str) -> bool:
    name = declared.strip().lower()
    # "string[]", "list<string>", "array of integer" all mean a list.
    if name.endswith("[]") or name.startswith(("list<", "array<", "sequence<", "set<")) \
            or name.startswith("array of "):
        return isinstance(value, list)
    expected = TYPE_CHECKS.get(name)
    if expected is None or value is None:
        return True
    if isinstance(value, bool) and bool not in expected:
        return False
    return isinstance(value, expected)


def extract_contract_fields(case: dict) -> list[str]:
    """Read the requested field names out of a case file, in any shape."""
    contract = case.get("output_contract") or case.get("output_contract_fields")
    if isinstance(contract, str):
        return [part.strip() for part in re.split(r"[,\n]", contract) if part.strip()]
    if isinstance(contract, list):
        names = []
        for item in contract:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict):
                for key in ("name", "field", "key", "id"):
                    if isinstance(item.get(key), str):
                        names.append(item[key])
                        break
        return names
    if isinstance(contract, dict):
        fields = contract.get("fields") or contract.get("required") or contract
        if isinstance(fields, dict):
            return list(fields.keys())
        if isinstance(fields, list):
            return [str(item) for item in fields]
    return []


# --------------------------------------------------------------------------
# value builders
# --------------------------------------------------------------------------

def _section_list(parsed: dict) -> list[dict]:
    return [
        {
            "title": item["title"],
            "level": item["level"],
            "number": item["number"],
            "page": item["page"],
            "bbox": item["bbox"],
        }
        for item in parsed.get("outline", [])
    ]


def _figure_list(parsed: dict) -> list[dict]:
    return [
        {
            "page": figure["page"],
            "bbox": figure["bbox"],
            "caption": (figure.get("caption") or {}).get("text"),
            "label": (figure.get("caption") or {}).get("number"),
            "confidence": figure.get("confidence"),
        }
        for figure in parsed.get("figures", [])
    ]


def _formula_list(parsed: dict) -> list[dict]:
    return [
        {
            "page": formula["page"],
            "bbox": formula["bbox"],
            "number": formula.get("number"),
            "text": formula.get("text"),
            "latex_guess": formula.get("latex_guess"),
            "confidence": formula.get("confidence"),
        }
        for formula in parsed.get("formulas", [])
    ]


def _table_list(parsed: dict) -> list[dict]:
    return [
        {
            "page": table["page"],
            "bbox": table["bbox"],
            "n_rows": table["n_rows"],
            "n_cols": table["n_cols"],
            "header_rows": table.get("header_rows", 0),
            "rows": table["rows"],
            "caption": (table.get("caption") or {}).get("caption"),
            "label": (table.get("caption") or {}).get("number"),
            "markdown": table.get("markdown"),
            "source": table.get("source"),
            "confidence": table.get("confidence"),
        }
        for table in parsed.get("tables", [])
    ]


def _plain_text(parsed: dict) -> str:
    return parsed.get("text", "")


def build_values(parsed: dict) -> dict:
    document = parsed.get("document", {})
    quality = parsed.get("quality", {})
    return {
        "title": document.get("title") or _first_title(parsed),
        "authors": document.get("authors") or _first_authors(parsed),
        "affiliations": _affiliations(parsed),
        "abstract": (parsed.get("abstract") or {}).get("text"),
        "keywords": _keywords(parsed),
        "sections": _section_list(parsed),
        "full_text": _plain_text(parsed),
        "tables": _table_list(parsed),
        "figures": _figure_list(parsed),
        "formulas": _formula_list(parsed),
        "references": parsed.get("references", []),
        "footnotes": parsed.get("footnotes", []),
        "page_count": document.get("pages"),
        "metadata": document.get("metadata", {}),
        "doi": _doi(parsed),
        "year": _year(parsed),
        "language": document.get("language"),
        "columns": [page.get("columns") for page in parsed.get("layout", {}).get("pages", [])],
        "table_columns": max((table.get("n_cols", 0) for table in parsed.get("tables") or []),
                             default=None),
        "reading_order": parsed.get("layout", {}).get("pages", []),
        "_quality": quality,
    }


def _first_title(parsed: dict) -> str | None:
    for block in parsed.get("blocks", []):
        if block.get("role") == "title" or block.get("type") == "title":
            return block.get("text")
    return None


def _first_authors(parsed: dict) -> str | None:
    for block in parsed.get("blocks", []):
        if block.get("role") == "authors":
            return block.get("text")
    for block in parsed.get("blocks", [])[:6]:
        text = block.get("text") or ""
        if "@" in text or len(re.findall(r"[A-Z][a-z]+ [A-Z]", text)) >= 3:
            return text
    return None


def _affiliations(parsed: dict) -> list[str]:
    text = _first_authors(parsed) or ""
    found = re.findall(
        r"((?:[A-Z][\w&.\-]*\s){0,3}(?:University|Institute|Laborator(?:y|ies)|Corporation|"
        r"College|Centre|Center|Inc\.|Ltd|Department|School)\b[^,;]{0,40})",
        text,
    )
    return sorted({item.strip() for item in found})


def _keywords(parsed: dict) -> list[str]:
    abstract = (parsed.get("abstract") or {}).get("text") or ""
    match = re.search(r"(?:keywords?|key words|index terms)\s*[:—-]\s*(.{0,200})",
                      abstract, re.I)
    if match:
        return [part.strip() for part in re.split(r"[,;]", match.group(1)) if part.strip()]
    return []


def _doi(parsed: dict) -> str | None:
    text = parsed.get("text", "")[:6000]
    match = re.search(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b", text)
    return match.group(0).rstrip(".,;") if match else None


def _year(parsed: dict) -> int | None:
    created = (parsed.get("document", {}).get("metadata") or {}).get("created") or ""
    match = re.search(r"(19|20)\d{2}", created)
    if match:
        return int(match.group(0))
    text = parsed.get("text", "")[:4000]
    years = [int(match.group(0)) for match in re.finditer(r"\b(19|20)\d{2}\b", text)]
    return max(years) if years else None


# --------------------------------------------------------------------------
# assembly
# --------------------------------------------------------------------------

UNRESOLVED_HINTS = {
    "full_text": "Use structure.blocks[].text in reading order.",
    "abstract": "Read structure.blocks[] between the Abstract heading and the next heading.",
    "tables": "Read tables[].rows; cells carry rowspan/colspan.",
    "formulas": "Read formulas[].latex_guess; verify against the page bbox.",
    "references": "Read references[].text with page and bbox anchors.",
}


def build_result(parsed: dict, case: dict | None = None, *, case_id: str | None = None,
                 input_path: str | None = None, task_text: str | None = None,
                 runtime: dict | None = None, status: str | None = None,
                 error: str | None = None) -> dict:
    """Assemble the result document the grader reads."""
    case = case or {}
    identifier = (case_id or case.get("case_id") or case.get("id")
                  or (case.get("input") or {}).get("case_id"))
    if not identifier and input_path:
        identifier = os.path.splitext(os.path.basename(input_path))[0]
    identifier = identifier or "unknown-case"

    requested = extract_contract_fields(case)
    values = build_values(parsed)
    declared_types = extract_contract_types(case)
    fields: dict = {}
    unresolved: list[dict] = []
    for name in requested:
        canonical = resolve_field(name)
        if canonical is None:
            fields[name] = None
            unresolved.append({
                "field": name,
                "reason": "no extractor is registered for this field name",
                "suggested_action": "read structure.blocks and derive it, or extend ALIASES",
            })
            continue
        value = values.get(canonical)
        if value in (None, "", [], {}):
            fields[name] = None
            unresolved.append({
                "field": name,
                "resolved_to": canonical,
                "reason": "nothing in this document matched the extractor",
                "suggested_action": UNRESOLVED_HINTS.get(canonical, "read structure.blocks"),
            })
        elif not type_matches(value, declared_types.get(name, "")):
            fields[name] = None
            unresolved.append({
                "field": name,
                "resolved_to": canonical,
                "reason": (f"the case declares {name!r} as {declared_types[name]!r} "
                           f"but the parser produced {type(value).__name__}"),
                "suggested_action": "read structure and reshape the value",
            })
        else:
            fields[name] = value

    quality = parsed.get("quality", {})
    if status is None:
        status = _derive_status(error, quality, unresolved)

    result = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "case_id": identifier,
        "status": status,
        "task": (task_text or case.get("task") or case.get("instruction") or "")[:4000],
        "input": {
            "path": input_path,
            "pages": parsed.get("document", {}).get("pages"),
            "backend": parsed.get("document", {}).get("backend"),
            "output_contract": requested,
        },
        "fields": fields,
        "unresolved": unresolved,
        "structure": {
            "document": parsed.get("document", {}),
            "layout": parsed.get("layout", {}),
            "outline": parsed.get("outline", []),
            "blocks": parsed.get("blocks", []),
            "tables": _table_list(parsed),
            "figures": _figure_list(parsed),
            "formulas": _formula_list(parsed),
            "references": parsed.get("references", []),
        },
        "evidence": {
            "anchors": "every block, table, figure and formula carries page + bbox (PDF points, top-left origin)",
            "quality": quality,
            "diagnostics": parsed.get("diagnostics", []),
        },
        "uncertainty": _uncertainty(parsed, unresolved),
        "runtime": runtime or {},
    }
    if error:
        result["error"] = error
    return result


def _derive_status(error, quality: dict, unresolved: list) -> str:
    if error:
        return "failed"
    recall = quality.get("char_recall")
    if recall is None:
        # No text layer: the text that exists came from OCR. A successful OCR
        # pass is a partial parse by definition, not a failure.
        return "partial" if quality.get("emitted_chars") else "needs_review"
    if recall >= 0.95 and not unresolved:
        return "success"
    if recall >= 0.6:
        return "partial"
    return "needs_review"


def _uncertainty(parsed: dict, unresolved: list) -> list[str]:
    notes: list[str] = []
    quality = parsed.get("quality", {})
    recall = quality.get("char_recall")
    if recall is None:
        ocr_pages = [d["page"] for d in parsed.get("diagnostics", [])
                     if d.get("code") == "ocr_used"]
        missing = [d["page"] for d in parsed.get("diagnostics", [])
                   if d.get("code") == "ocr_unavailable"]
        if ocr_pages:
            notes.append(f"page(s) {ocr_pages} had no text layer; text comes from OCR and "
                         "character recall cannot be audited against embedded glyphs")
        if missing:
            notes.append(f"page(s) {missing} had no text layer and no OCR engine was "
                         "available; their text is not recoverable in this environment")
    if isinstance(recall, float) and recall < 0.995:
        notes.append(
            f"character recall {recall:.3f}: {quality.get('native_chars', 0)} glyph "
            f"characters were present, {quality.get('emitted_chars', 0)} were emitted"
        )
    if quality.get("order_violations"):
        notes.append(f"{quality['order_violations']} reading-order back-jumps detected")
    if quality.get("spaces_synthesised"):
        notes.append(
            f"{quality['spaces_synthesised']} word gaps were synthesised from geometry; "
            "the PDF contains almost no space glyphs"
        )
    if any(d.get("code") == "truncated_file" for d in parsed.get("diagnostics", [])):
        notes.append("the input PDF is truncated: some objects never arrived, so "
                     "missing content is a property of the file, not of the parser")
    suspect = [b for b in parsed.get("blocks", []) if b.get("encoding_suspect")]
    if suspect:
        notes.append(f"{len(suspect)} block(s) look like an undecodable font encoding and are flagged")
    for table in parsed.get("tables", []):
        if table.get("confidence", 1) < 0.7:
            notes.append(f"table on page {table['page']} is a borderless reconstruction "
                         f"(confidence {table['confidence']})")
    for diagnostic in parsed.get("diagnostics", [])[:6]:
        notes.append(diagnostic.get("message", str(diagnostic)))
    if unresolved:
        notes.append(f"{len(unresolved)} contract field(s) need reasoning, listed under 'unresolved'")
    return notes


def load_case(path: str | None) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
