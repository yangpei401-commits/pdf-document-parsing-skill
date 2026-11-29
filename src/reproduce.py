"""Runnable evidence for the skill: rebuild the corpus, run the benchmark, parse
any real PDFs that are available, and write one summary.

This is the bundle entrypoint. It touches only the public API of the package
(:mod:`pdfstruct`), so a run here also proves the package works from a clean
import path.

    python3 src/reproduce.py --out results --pdfs /path/to/pdfs

Writes:
    results/summary.json   machine-readable metrics and provenance
    results/parsed/*.json  full parse of each real PDF, if any were supplied
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import platform
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from pdfstruct import __version__                 # noqa: E402
from pdfstruct.engine import open_pdf             # noqa: E402
from pdfstruct.pipeline import parse_document     # noqa: E402


class _Tee:
    """Write stdout to the console and to run.log as UTF-8.

    The log must be plain UTF-8: the bundle's trace anchors are checked by
    searching for step text verbatim in this file, and a UTF-16 log from a
    shell redirect silently defeats that.
    """

    def __init__(self, path: str):
        self.file = open(path, "w", encoding="utf-8", newline="\n")

    def write(self, text: str) -> int:
        sys.__stdout__.write(text)
        self.file.write(text)
        self.file.flush()
        return len(text)

    def flush(self) -> None:
        sys.__stdout__.flush()
        self.file.flush()


def run_benchmark(out_dir: str) -> dict:
    """Build the fixture corpus and evaluate it; return the report."""
    corpus = os.path.join(out_dir, "corpus")
    make = os.path.join(ROOT, "tests", "make_corpus.py")
    evaluate = os.path.join(ROOT, "tests", "evaluate.py")
    started = time.time()
    subprocess.run([sys.executable, make, corpus], check=True,
                   capture_output=True, text=True)
    print(f"corpus built in {time.time() - started:.2f}s -> {corpus}")
    completed = subprocess.run([sys.executable, evaluate, corpus], check=True,
                               capture_output=True, text=True)
    # Print the child's output so it lands in the log as well as the console.
    sys.stdout.write(completed.stdout)
    with open(os.path.join(corpus, "eval_report.json"), "r", encoding="utf-8") as handle:
        return json.load(handle)


def parse_real_pdfs(pdf_dir: str, out_dir: str) -> list[dict]:
    records = []
    target = os.path.join(out_dir, "parsed")
    os.makedirs(target, exist_ok=True)
    for path in sorted(glob.glob(os.path.join(pdf_dir, "*.pdf"))):
        started = time.time()
        name = os.path.splitext(os.path.basename(path))[0]
        try:
            document = open_pdf(path)
            parsed = parse_document(document)
        except Exception as exc:
            records.append({"pdf": os.path.basename(path), "ok": False,
                            "error": f"{type(exc).__name__}: {exc}"})
            print(f"  {name}: FAILED {type(exc).__name__}: {exc}")
            continue
        elapsed = time.time() - started
        payload = {
            key: parsed[key]
            for key in ("document", "layout", "outline", "tables", "figures",
                        "formulas", "references", "quality")
        }
        with open(os.path.join(target, f"{name}.json"), "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        quality = parsed["quality"]
        record = {
            "pdf": os.path.basename(path),
            "ok": True,
            "bytes": os.path.getsize(path),
            "pages": document.page_count,
            "backend": document.backend,
            "seconds": round(elapsed, 2),
            "pages_per_second": round(document.page_count / max(elapsed, 1e-6), 2),
            "char_recall": quality["char_recall"],
            "order_violations": quality["order_violations"],
            "spaces_synthesised": quality["spaces_synthesised"],
            "tables": len(parsed["tables"]),
            "figures": len(parsed["figures"]),
            "formulas": len(parsed["formulas"]),
            "headings": len(parsed["outline"]),
            "references": len(parsed["references"]),
        }
        print(f"  {name}: {record['pages']}p {record['seconds']}s "
              f"recall={record['char_recall']} tables={record['tables']} "
              f"headings={record['headings']}")
        records.append(record)
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the parser benchmark and optional real-PDF parses.")
    parser.add_argument("--out", default=os.path.join(ROOT, "results"))
    parser.add_argument("--pdfs", default=None, help="directory of real PDFs to parse")
    args = parser.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    sys.stdout = _Tee(os.path.join(args.out, "run.log"))
    started = time.time()
    print(f"pdfstruct {__version__} on python {platform.python_version()} "
          f"({platform.system()} {platform.release()})")

    report = run_benchmark(args.out)
    real = parse_real_pdfs(args.pdfs, args.out) if args.pdfs else []

    summary = {
        "skill": "pdf-document-parsing",
        "version": __version__,
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "wall_time_s": round(time.time() - started, 2),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "dependencies": "standard library only (optional: PyMuPDF for the fallback backend)",
        "benchmark": report.get("aggregate", {}),
        "benchmark_tables": report.get("aggregate_tables", {}),
        "benchmark_cases": report.get("cases", []),
        "real_pdfs": real,
    }
    path = os.path.join(args.out, "summary.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
    print(f"wrote {path} in {summary['wall_time_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
