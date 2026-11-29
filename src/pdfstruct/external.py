"""Fallback text extraction through tools the environment may provide.

The challenge declares `pdf-text-tool`, `pdf-render-tool` and `ocr-tool` as runtime
resources. The built-in reader needs no help with ordinary PDFs, but a page whose
content stream or font map defeats it can still be readable by a tool built for
exactly that. This module probes for such tools and asks them only when the parser
came back with nothing for a page - it never overrides text the parser did read.

Nothing here is required: with no tool installed every function returns empty and
the caller reports the page as it would have anyway.
"""

from __future__ import annotations

import os
import shutil
import subprocess

# name -> argv template; {path} and {page} are filled per call, page is 1-based.
TOOLS = {
    "pdf-text-tool": ["{path}"],
    "pdftotext": ["-layout", "-f", "{page}", "-l", "{page}", "{path}", "-"],
    "mutool": ["draw", "-F", "txt", "-o", "-", "{path}", "{page}"],
}
TIMEOUT_S = 60


def available() -> list[str]:
    """Tools present on PATH, in the order they are trusted."""
    return [name for name in TOOLS if shutil.which(name)]


def _argv_for(binary: str, args: list[str]) -> list[str]:
    """Wrap .cmd/.bat shims so they can be executed on Windows."""
    if os.name == "nt" and binary.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", binary, *args]
    return [binary, *args]


def _run(argv: list[str]) -> str | None:
    try:
        completed = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0 or not completed.stdout.strip():
        return None
    return completed.stdout


def page_texts(pdf_path: str, pages: list[int]) -> tuple[dict[int, str], str | None]:
    """Text for the requested 1-based pages, plus the tool that produced it."""
    engines = available()
    if not engines:
        return {}, None
    for engine in engines:
        template = TOOLS[engine]
        found: dict[int, str] = {}
        for page in pages:
            # Resolve first: on Windows a .cmd shim is only executable through
            # cmd /c, and the bare name tells _argv_for nothing about the type.
            resolved = shutil.which(engine) or engine
            argv = _argv_for(resolved, [
                part.format(path=pdf_path, page=str(page)) for part in template
            ])
            output = _run(argv)
            if output and output.strip():
                found[page] = output.replace("\f", "\n").strip()
        if found:
            return found, engine
    return {}, None


def pages_without_text(pdf) -> list[int]:
    """1-based page numbers where the parser recovered nothing at all."""
    empty = []
    for index, page in enumerate(pdf.pages):
        if page.char_count == 0 and not page.images:
            empty.append(index + 1)
    return empty
