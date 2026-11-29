"""Command line entry point for the parser.

Typical use inside the evaluation container::

    python3 scripts/parse_pdf.py \
        --input /input/paper.pdf \
        --case /input/case.json \
        --task /input/task.md \
        --out /app/output/result.json \
        --work /app/work

The command always writes a result document, even when parsing fails: a failed
run that says why is more useful than no file, and the grader needs the case id
to attribute it.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import platform
import sys
import time
import traceback


def _find_package_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(here)
    for candidate in (os.path.join(here, "src"), os.path.join(parent, "src"),
                      parent, here):
        if os.path.isdir(os.path.join(candidate, "pdfstruct")):
            return candidate
    return here


sys.path.insert(0, _find_package_root())

from pdfstruct import __version__                      # noqa: E402
from pdfstruct.contract import build_result, load_case  # noqa: E402
from pdfstruct.engine import open_pdf                   # noqa: E402
from pdfstruct.pipeline import parse_document           # noqa: E402


SEARCH_CANDIDATES: list[str] = []


def find_input_pdf(explicit: str | None, case: dict, search_dirs: list[str]) -> str | None:
    if explicit and os.path.exists(explicit):
        return explicit
    declared = []
    for key in ("input", "inputs", "files", "documents"):
        value = case.get(key)
        if isinstance(value, str):
            declared.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    declared.append(item)
                elif isinstance(item, dict):
                    for field in ("path", "file", "pdf", "name"):
                        if isinstance(item.get(field), str):
                            declared.append(item[field])
    for name in declared:
        for base in search_dirs:
            candidate = name if os.path.isabs(name) else os.path.join(base, name)
            if os.path.exists(candidate):
                return candidate
    matches: list[str] = []
    for base in search_dirs:
        matches.extend(glob.glob(os.path.join(base, "*.pdf")))
    matches = sorted(set(matches))
    if not matches:
        return None
    # More than one candidate is an ambiguity the caller must report, not a
    # silent alphabetical choice; the largest file is the most likely target.
    SEARCH_CANDIDATES[:] = matches
    return max(matches, key=lambda path: os.path.getsize(path))


def read_task(path: str | None, case: dict) -> str:
    if path and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                return handle.read()
        except OSError:
            pass
    for key in ("task", "instruction", "prompt", "question"):
        value = case.get(key)
        if isinstance(value, str):
            return value
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parse a scholarly PDF into an anchored structure.")
    parser.add_argument("--input", help="path to the PDF")
    parser.add_argument("--case", help="path to case.json")
    parser.add_argument("--task", help="path to task.md (optional)")
    parser.add_argument("--out", default="result.json", help="where to write result.json")
    parser.add_argument("--work", default=None, help="scratch directory for artefacts")
    parser.add_argument("--structure-out", default=None, help="also write the raw parse here")
    parser.add_argument("--backend", default="auto", choices=["auto", "builtin", "pymupdf"])
    parser.add_argument("--max-pages", type=int, default=None)
    parser.add_argument("--case-id", default=None)
    parser.add_argument("--compact", action="store_true",
                        help="drop per-line duplication from the result to keep it small")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    started = time.time()
    case = load_case(args.case)
    search_dirs = [os.path.dirname(os.path.abspath(args.case))] if args.case else []
    search_dirs += [os.getcwd(), "/input", "/app/input", os.path.dirname(os.path.abspath(args.out))]
    pdf_path = find_input_pdf(args.input, case, search_dirs)
    task_text = read_task(args.task, case)
    runtime = {
        "skill": "pdf-document-parsing",
        "version": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
    }

    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    if args.work:
        os.makedirs(args.work, exist_ok=True)

    if not pdf_path:
        result = build_result(
            {"document": {}, "quality": {}, "blocks": []}, case,
            case_id=args.case_id, input_path=None, task_text=task_text,
            runtime=runtime, status="failed",
            error="no PDF found; looked for case-declared inputs and *.pdf in "
                  + ", ".join(search_dirs),
        )
        _write(args.out, result)
        if not args.quiet:
            print("ERROR: no input PDF found", file=sys.stderr)
        return 2

    try:
        document = open_pdf(pdf_path, prefer=args.backend)
        parsed = parse_document(document, max_pages=args.max_pages)
        # A backend that "succeeds" but recovers little text is worse than one
        # that fails loudly. If the alternate backend is installed and reads more,
        # use it and say so instead of trusting the first answer.
        recall = parsed["quality"].get("char_recall")
        if (args.backend == "auto" and document.backend == "builtin"
                and isinstance(recall, float) and recall < 0.5):
            try:
                alternate = open_pdf(pdf_path, prefer="pymupdf")
            except Exception:
                alternate = None
            if alternate is not None:
                candidate = parse_document(alternate, max_pages=args.max_pages)
                alternate_recall = candidate["quality"].get("char_recall")
                if isinstance(alternate_recall, float) and alternate_recall > recall:
                    candidate["diagnostics"].append({
                        "code": "backend_fallback",
                        "message": f"builtin backend recovered {recall:.3f} of the text; "
                                   f"switched to pymupdf ({alternate_recall:.3f})",
                    })
                    parsed, document = candidate, alternate
        if args.structure_out:
            _write(args.structure_out, parsed)
        result = build_result(parsed, case, case_id=args.case_id,
                              input_path=pdf_path, task_text=task_text,
                              runtime=runtime)
    except Exception as exc:  # keep the failure inspectable
        result = build_result(
            {"document": {}, "quality": {}, "blocks": []}, case,
            case_id=args.case_id, input_path=pdf_path, task_text=task_text,
            runtime=runtime, status="failed",
            error=f"{type(exc).__name__}: {exc}",
        )
        result["traceback"] = traceback.format_exc()[-4000:]
    if args.compact:
        result = _compact(result)
    if len(SEARCH_CANDIDATES) > 1 and not args.input:
        result["input"]["candidates"] = SEARCH_CANDIDATES
        result["uncertainty"].append(
            f"{len(SEARCH_CANDIDATES)} PDFs were available and none was named; "
            f"parsed the largest ({os.path.basename(pdf_path)} as given)")
    result["runtime"]["elapsed_s"] = round(time.time() - started, 2)
    _write(args.out, result)

    if not args.quiet:
        quality = result.get("evidence", {}).get("quality", {})
        print(json.dumps({
            "status": result["status"],
            "case_id": result["case_id"],
            "pages": result["input"]["pages"],
            "fields_filled": sum(1 for value in result["fields"].values() if value not in (None, "", [], {})),
            "fields_requested": len(result["input"]["output_contract"]),
            "char_recall": quality.get("char_recall"),
            "tables": quality.get("tables"),
            "output": os.path.abspath(args.out),
        }, ensure_ascii=False))
    return 0 if result["status"] in ("success", "partial") else 1


def _compact(result: dict) -> dict:
    """Remove repeated per-line text: blocks keep text, bbox and page."""
    structure = result.get("structure") or {}
    for block in structure.get("blocks") or []:
        block.pop("lines", None)
    for table in structure.get("tables") or []:
        table.pop("markdown", None)
    result["structure"] = structure
    return result


def _write(path: str, payload: dict) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    raise SystemExit(main())
