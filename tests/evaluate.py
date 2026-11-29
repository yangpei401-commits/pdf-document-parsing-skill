"""Measure the parser against a naive baseline on the generated corpus.

Three token streams are compared with the same metric, the longest common
subsequence (LCS) between produced and ground-truth token order:

``skill``
    the parser's reading-order text.

``stream_spaced``
    glyphs in content-stream order with the *same* gap-based space insertion the
    parser uses. This isolates layout analysis: the only difference is that this
    baseline never reorders anything.

``stream_raw``
    glyphs in content-stream order with no space synthesis at all, which is what
    a minimal extractor returns for a PDF that encodes word gaps as kerning.

LCS is used rather than edit distance because it penalises both missing tokens
and tokens arriving in the wrong order, which is the failure the skill claims to
fix. Numbers are written to ``eval_report.json`` so the claim can be re-checked.
"""

from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))

from pdfstruct.engine import open_pdf          # noqa: E402
from pdfstruct.layout import join_glyphs       # noqa: E402
from pdfstruct.pipeline import parse_document   # noqa: E402

TOKEN = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)?|[\u3400-\u9fff]")


def tokens(text: str) -> list[str]:
    return TOKEN.findall(text.lower())


def char_stream(text: str) -> list[str]:
    """Characters only, spaces and punctuation removed: separates 'the tokens
    are separated differently' from 'the text is wrong'."""
    return [ch for ch in text.lower() if ch.isalnum()]


def lcs_ratio(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    if len(a) * len(b) > 4_000_000:  # keep the DP affordable
        a = a[:2000]
        b = b[:2000]
    previous = [0] * (len(b) + 1)
    for token_a in a:
        current = [0]
        for index, token_b in enumerate(b, start=1):
            if token_a == token_b:
                current.append(previous[index - 1] + 1)
            else:
                current.append(max(current[index - 1], previous[index]))
        previous = current
    return previous[-1] / max(len(a), len(b))


def stream_tokens(page, spaced: bool) -> list[str]:
    glyphs = sorted(page.glyphs, key=lambda g: g.seq)
    if spaced:
        text, _ = join_glyphs(glyphs)
        return tokens(text)
    return tokens("".join(g.text for g in glyphs))


def normalise_cell(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def cell_accuracy(truth_rows, predicted_rows) -> float:
    if not truth_rows or not predicted_rows:
        return 0.0
    if len(truth_rows) != len(predicted_rows):
        return 0.0
    total = 0
    hits = 0
    for truth_row, predicted_row in zip(truth_rows, predicted_rows):
        if len(truth_row) != len(predicted_row):
            return 0.0
        for truth_cell, predicted_cell in zip(truth_row, predicted_row):
            truth_text = normalise_cell(truth_cell if isinstance(truth_cell, str)
                                        else truth_cell.get("text", ""))
            predicted_text = normalise_cell(
                predicted_cell if isinstance(predicted_cell, str)
                else predicted_cell.get("text", ""))
            total += 1
            if truth_text == predicted_text:
                hits += 1
    return hits / total if total else 0.0


def bbox_iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def heading_scores(truth_headings, predicted_outline) -> dict:
    # Whitespace is a typesetting detail: "1 引言" and "1引言" are the same heading,
    # and Chinese text often has no space after the number at all.
    normalise = lambda value: re.sub(r"\s+", "", str(value)).lower()  # noqa: E731
    truth = [normalise(item) for item in truth_headings]
    predicted = [normalise(item["title"]) for item in predicted_outline]
    if not truth:
        return {"precision": None, "recall": None, "f1": None, "predicted": len(predicted)}
    matched = 0
    used = set()
    for item in truth:
        for index, candidate in enumerate(predicted):
            if index in used:
                continue
            if item == candidate or item in candidate or candidate in item:
                used.add(index)
                matched += 1
                break
    precision = matched / len(predicted) if predicted else 0.0
    recall = matched / len(truth)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 3), "recall": round(recall, 3),
            "f1": round(f1, 3), "truth": len(truth), "predicted": len(predicted)}


def evaluate_case(truth_path: str) -> dict:
    with open(truth_path, "r", encoding="utf-8") as handle:
        truth = json.load(handle)
    pdf_path = os.path.join(os.path.dirname(truth_path), truth["pdf"])
    record = {"case_id": truth["case_id"], "pdf": truth["pdf"]}

    try:
        document = open_pdf(pdf_path)
        parsed = parse_document(document)
        record["opened"] = True
        record["backend"] = document.backend
    except Exception as exc:
        record.update({"opened": False, "error": f"{type(exc).__name__}: {exc}"})
        if truth.get("expect_failure"):
            record["failure_handled"] = True
        return record

    if truth.get("expect_failure"):
        record["failure_handled"] = False
        record["note"] = "document declared as unreadable was parsed anyway"
        return record

    truth_tokens = tokens(" ".join(truth.get("tokens") or []))
    skill_tokens = tokens(parsed.get("text", ""))
    spaced = []
    plain = []
    for page in document.pages:
        spaced.extend(stream_tokens(page, spaced=True))
        plain.extend(stream_tokens(page, spaced=False))

    record["tokens"] = {"truth": len(truth_tokens), "skill": len(skill_tokens),
                        "stream_spaced": len(spaced), "stream_raw": len(plain)}
    record["reading_order"] = {
        "skill": round(lcs_ratio(truth_tokens, skill_tokens), 4),
        "stream_spaced": round(lcs_ratio(truth_tokens, spaced), 4),
        "stream_raw": round(lcs_ratio(truth_tokens, plain), 4),
    }
    truth_chars = char_stream(" ".join(truth.get("tokens") or []))
    record["char_order"] = {
        "skill": round(lcs_ratio(truth_chars, char_stream(parsed.get("text", ""))), 4),
    }

    # detected columns per page
    detected = [page["columns"] for page in parsed["layout"]["pages"]]
    expected = truth.get("columns") or []
    record["columns"] = {"expected": expected, "detected": detected,
                         "match": detected[:len(expected)] == expected}

    # tables
    truth_tables = truth.get("tables") or []
    if truth_tables:
        predicted_tables = parsed.get("tables") or []
        scores = []
        for truth_table in truth_tables:
            best = 0.0
            for predicted in predicted_tables:
                if predicted["page"] != truth_table["page"]:
                    continue
                overlap = bbox_iou(truth_table["bbox"], predicted["bbox"])
                if overlap < 0.3 and abs(predicted["bbox"][1] - truth_table["bbox"][1]) > 40:
                    continue
                best = max(best, cell_accuracy(truth_table["rows"], predicted["rows"]))
            scores.append(best)
        record["tables"] = {
            "count_truth": len(truth_tables),
            "count_predicted": len(predicted_tables),
            "cell_accuracy": round(sum(scores) / len(scores), 4) if scores else 0.0,
        }
    else:
        record["tables"] = {"count_truth": 0,
                            "count_predicted": len(parsed.get("tables") or [])}

    if truth.get("headings"):
        record["headings"] = heading_scores(truth["headings"], parsed.get("outline") or [])
    if truth.get("formula_count"):
        record["formulas"] = {"expected": truth["formula_count"],
                              "detected": len(parsed.get("formulas") or [])}
    if truth.get("needs_ocr"):
        diagnostics = [d for d in (parsed.get("diagnostics") or []) if isinstance(d, dict)]
        codes = [d.get("code") for d in diagnostics]
        engines = {b.get("ocr_engine") for b in parsed.get("blocks", [])
                   if b.get("source") == "ocr"}
        record["ocr"] = {
            "native_chars": parsed["quality"]["native_chars"],
            "used": "ocr_used" in codes,
            "engine": sorted(e for e in engines if e),
            "unavailable": "ocr_unavailable" in codes,
            "recovered_chars": sum(len(b.get("text") or "") for b in parsed.get("blocks", [])
                                   if b.get("source") == "ocr"),
        }
    record["char_recall"] = parsed["quality"]["char_recall"]
    return record


def main(corpus_dir: str) -> int:
    truth_files = sorted(
        os.path.join(corpus_dir, name) for name in os.listdir(corpus_dir)
        if name.endswith(".truth.json")
    )
    records = [evaluate_case(path) for path in truth_files]
    report = {"corpus": corpus_dir, "cases": records}
    text_cases = [r for r in records if r.get("reading_order")]
    if text_cases:
        report["aggregate"] = {
            "cases": len(text_cases),
            "skill_mean": round(sum(r["reading_order"]["skill"] for r in text_cases)
                                / len(text_cases), 4),
            "stream_spaced_mean": round(sum(r["reading_order"]["stream_spaced"]
                                            for r in text_cases) / len(text_cases), 4),
            "stream_raw_mean": round(sum(r["reading_order"]["stream_raw"]
                                         for r in text_cases) / len(text_cases), 4),
        }
    table_cases = [r for r in records if r.get("tables", {}).get("count_truth")]
    if table_cases:
        report["aggregate_tables"] = {
            "cases": len(table_cases),
            "cell_accuracy_mean": round(sum(r["tables"]["cell_accuracy"] for r in table_cases)
                                        / len(table_cases), 4),
        }
    with open(os.path.join(corpus_dir, "eval_report.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)

    print(f"{'case':<16}{'skill':>8}{'spaced':>8}{'raw':>8}{'tables':>8}{'heads':>8}{'chars':>8}")
    for record in records:
        if not record.get("opened"):
            print(f"{record['case_id']:<16}  opening failed: {record.get('error')}")
            continue
        order = record.get("reading_order") or {}
        table_score = record.get("tables", {}).get("cell_accuracy")
        heading_score = record.get("headings", {}).get("f1")
        print(f"{record['case_id']:<16}"
              f"{order.get('skill', 0):>8.3f}{order.get('stream_spaced', 0):>8.3f}"
              f"{order.get('stream_raw', 0):>8.3f}"
              f"{(table_score if table_score is not None else 0):>8.3f}"
              f"{(heading_score if heading_score is not None else 0):>8.3f}"
              f"{(record.get('char_order') or {}).get('skill', 0):>8.3f}")
    if "aggregate" in report:
        aggregate = report["aggregate"]
        print(f"\nmean LCS  skill {aggregate['skill_mean']:.3f}  "
              f"stream+spaces {aggregate['stream_spaced_mean']:.3f}  "
              f"stream raw {aggregate['stream_raw_mean']:.3f}")
    if "aggregate_tables" in report:
        print(f"mean table cell accuracy {report['aggregate_tables']['cell_accuracy_mean']:.3f}")
    print(f"\nreport: {os.path.join(corpus_dir, 'eval_report.json')}")
    return 0


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "corpus")
    raise SystemExit(main(target))
