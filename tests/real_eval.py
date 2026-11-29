"""Measure heading detection against the papers' own printed section numbers.

The synthetic fixtures prove layout logic but say nothing about real typesetting.
The ground truth here is the section numbering printed in each paper, which is a
fact about the document rather than an output of the parser, so precision and
recall can be computed honestly.

    python3 tests/real_eval.py --pdfs /path/to/pdfs

A PDF whose name has no ground-truth file is skipped; nothing is guessed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from pdfstruct.engine import open_pdf          # noqa: E402
from pdfstruct.pipeline import parse_document   # noqa: E402


def load_truth() -> dict[str, dict]:
    path = os.path.join(HERE, "real_ground_truth", "sections.json")
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def evaluate(pdf_path: str, expected: list[str]) -> dict:
    parsed = parse_document(open_pdf(pdf_path))
    detected = [heading["number"] for heading in parsed["outline"] if heading["number"]]
    expected_set = set(expected)
    detected_set = set(detected)
    hits = expected_set & detected_set
    precision = len(hits) / len(detected_set) if detected_set else 0.0
    recall = len(hits) / len(expected_set) if expected_set else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "pdf": os.path.basename(pdf_path),
        "expected": len(expected_set),
        "detected": len(detected_set),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "missing": sorted(expected_set - detected_set),
        "spurious": sorted(detected_set - expected_set),
        "heading_total": len(parsed["outline"]),
    }


def load_page_order() -> dict:
    path = os.path.join(HERE, "real_ground_truth", "page_order.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def order_score(pdf_path: str, annotation: dict) -> dict:
    """Compare the produced block order against the annotated paragraph order."""
    parsed = parse_document(open_pdf(pdf_path))
    blocks = [b for b in parsed["blocks"] if b.get("type") in ("paragraph", "formula")]
    positions: dict[int, int] = {}
    missing = []
    for index, item in enumerate(annotation["expected"]):
        found = None
        for position, block in enumerate(blocks):
            if block.get("page") != annotation["page"]:
                continue
            if item["prefix"] in (block.get("text") or ""):
                found = position
                break
        if found is None:
            missing.append(item["prefix"])
        else:
            positions[index] = found

    found_order = [index for index, _ in sorted(positions.items(), key=lambda kv: kv[1])]
    inversions = 0
    total_pairs = 0
    ordered = [index for index in sorted(positions)]
    for i, left in enumerate(ordered):
        for right in ordered[i + 1:]:
            total_pairs += 1
            if positions[right] < positions[left]:
                inversions += 1
    pairs = len(positions)
    return {
        "page": annotation["page"],
        "annotated": len(annotation["expected"]),
        "found": pairs,
        "missing": missing,
        "inversions": inversions,
        "pairs_compared": total_pairs,
        "order_accuracy": round(1 - inversions / total_pairs, 4) if total_pairs else 0.0,
        "sequence_matches": found_order == ordered,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score heading detection on real papers.")
    parser.add_argument("--pdfs", required=True, help="directory containing the PDFs")
    parser.add_argument("--out", default=None, help="write the JSON report here")
    args = parser.parse_args(argv)

    truth = load_truth()
    records = []
    print(f"{'pdf':<18}{'expected':>9}{'detected':>9}{'precision':>11}{'recall':>8}{'f1':>8}")
    for name, payload in truth.items():
        path = os.path.join(args.pdfs, f"{name}.pdf")
        if not os.path.exists(path):
            print(f"{name:<18} skipped (no {name}.pdf in {args.pdfs})")
            continue
        record = evaluate(path, payload["numbers"])
        records.append(record)
        print(f"{record['pdf']:<18}{record['expected']:>9}{record['detected']:>9}"
              f"{record['precision']:>11.3f}{record['recall']:>8.3f}{record['f1']:>8.3f}")
        if record["missing"]:
            print(f"    missing: {', '.join(record['missing'])}")
        if record["spurious"]:
            print(f"    spurious: {', '.join(record['spurious'])}")

    # Annotated page order, where an annotation exists.
    order_records = []
    for name, annotation in load_page_order().items():
        path = os.path.join(args.pdfs, f"{name}.pdf")
        if not os.path.exists(path):
            continue
        record = order_score(path, annotation)
        order_records.append(record)
        print(f"{name} page {record['page']} order: found {record['found']}/"
              f"{record['annotated']}, inversions {record['inversions']}/"
              f"{record['pairs_compared']}, accuracy {record['order_accuracy']:.3f}")
        if record["missing"]:
            print(f"    not found: {', '.join(record['missing'])}")

    if records:
        mean_p = sum(r["precision"] for r in records) / len(records)
        mean_r = sum(r["recall"] for r in records) / len(records)
        print(f"\nmean precision {mean_p:.3f}  mean recall {mean_r:.3f}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump({"papers": records, "page_order": order_records}, handle,
                      ensure_ascii=False, indent=2)
        print(f"report: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
