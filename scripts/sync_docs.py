"""Rewrite the numbers in the prose from the measured artefacts.

Kept as a script rather than a one-off: the documentation quotes measurements, and
those measurements change whenever the parser does. Run it after
``src/reproduce.py`` and ``tests/real_eval.py``, then run ``check_docs.py``.

    python3 scripts/sync_docs.py
"""

from __future__ import annotations

import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

FIXTURE_LABELS = {
    "two_column": "two-column",
    "three_column": "three-column",
    "table_merged": "merged-table",
    "table_paged": "paged-table",
    "equations": "equations",
    "chinese_two_column": "Chinese two-column",
    "scanned": "scanned (OCR)",
}
REAL_LABELS = {
    "tracemonkey": "tracemonkey (PLDI'09, 1.0 MB)",
    "1706.03762": "1706.03762 (Attention, 1.5 MB)",
    "2105.05233": "2105.05233 (DDPM, 1.7 MB)",
}


def load(relative):
    path = os.path.join(ROOT, relative)
    if not os.path.exists(path):
        raise SystemExit(f"missing {relative}; run the measurement scripts first")
    with io.open(path, encoding="utf-8") as handle:
        return json.load(handle)


def fmt(value, dash="—"):
    return dash if value is None else f"{value:.3f}"


def replace_block(text: str, start_marker: str, end_marker: str, block: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start)
    return text[:start] + block + text[end:]


def main() -> int:
    summary = load("results/summary.json")
    report = load("results/corpus/eval_report.json")
    headings = load("results/real_heading_report.json")

    cases = {case["case_id"]: case for case in report["cases"]}
    aggregate = summary["benchmark"]
    real = {item["pdf"].replace(".pdf", ""): item for item in summary["real_pdfs"]}

    rows = []
    for name, label in FIXTURE_LABELS.items():
        case = cases.get(name) or {}
        order = case.get("reading_order") or {}
        rows.append({
            "label": label,
            "skill": order.get("skill", 0.0),
            "spaced": order.get("stream_spaced", 0.0),
            "raw": order.get("stream_raw", 0.0),
            "chars": (case.get("char_order") or {}).get("skill", 0.0),
            "cells": (case.get("tables") or {}).get("cell_accuracy"),
            "heads": (case.get("headings") or {}).get("f1"),
        })

    # ---- README ---------------------------------------------------------
    readme_path = os.path.join(ROOT, "README.md")
    readme = io.open(readme_path, encoding="utf-8").read()
    table = ["| Fixture | This parser | stream order + spaces | stream order, raw | char-level |",
             "|---|---|---|---|---|"]
    for row in rows:
        table.append(f"| {row['label']} | **{fmt(row['skill'])}** | {fmt(row['spaced'])} | "
                     f"{fmt(row['raw'])} | {fmt(row['chars'])} |")
    table.append(f"| mean | **{aggregate['skill_mean']:.3f}** | "
                 f"{aggregate['stream_spaced_mean']:.3f} | {aggregate['stream_raw_mean']:.3f} | — |")
    readme = replace_block(readme, "| Fixture | This parser |", "\n\nTable reconstruction",
                           "\n".join(table))

    real_rows = ["| PDF | Pages | Time | Char recall | Tables | Headings |",
                 "|---|---|---|---|---|---|"]
    for key, label in REAL_LABELS.items():
        record = real.get(key)
        if not record:
            continue
        real_rows.append(f"| {label} | {record['pages']} | {record['seconds']:.2f} s | "
                         f"{record['char_recall']:.3f} | {record['tables']} | {record['headings']} |")
    readme = replace_block(readme, "| PDF | Pages | Time | Char recall |",
                           "\n\nPer-case detail", "\n".join(real_rows))
    cell_accuracy = summary["benchmark_tables"]["cell_accuracy_mean"]
    readme = readme.replace("Table reconstruction on the fixtures: **1.000** cell accuracy",
                            f"Table reconstruction on the fixtures: **{cell_accuracy:.3f}** cell accuracy")
    io.open(readme_path, "w", encoding="utf-8", newline="\n").write(readme)

    # ---- references/EVAL.md --------------------------------------------
    eval_path = os.path.join(ROOT, "references", "EVAL.md")
    evaldoc = io.open(eval_path, encoding="utf-8").read()
    table = ["| Fixture | Parser | stream + spaces | stream raw | char-level | Table cells | Heading F1 |",
             "|---|---|---|---|---|---|---|"]
    for row in rows:
        table.append(f"| {row['label']} | **{fmt(row['skill'])}** | {fmt(row['spaced'])} | "
                     f"{fmt(row['raw'])} | {fmt(row['chars'])} | "
                     f"{fmt(row['cells'])} | {fmt(row['heads'])} |")
    table.append(f"| **mean** | **{aggregate['skill_mean']:.3f}** | "
                 f"{aggregate['stream_spaced_mean']:.3f} | {aggregate['stream_raw_mean']:.3f} | — | "
                 f"**{cell_accuracy:.3f}** | — |")
    evaldoc = replace_block(evaldoc, "| Fixture | Parser |", "\n\nReading the table:",
                            "\n".join(table))

    heading_rows = ["| Paper | Sections expected | Detected | Precision | Recall | Note |",
                    "|---|---|---|---|---|---|"]
    for record in headings["papers"]:
        note = "missing " + ", ".join(record["missing"]) if record["missing"] else "exact"
        heading_rows.append(f"| {record['pdf']} | {record['expected']} | {record['detected']} | "
                            f"{record['precision']:.3f} | {record['recall']:.3f} | {note} |")
    if headings["papers"]:
        mean_p = sum(r["precision"] for r in headings["papers"]) / len(headings["papers"])
        mean_r = sum(r["recall"] for r in headings["papers"]) / len(headings["papers"])
        heading_rows.append(f"| **mean** | | | **{mean_p:.3f}** | **{mean_r:.3f}** | |")
    evaldoc = replace_block(evaldoc, "| Paper | Sections expected |",
                            "\n\nThe audit that produced this", "\n".join(heading_rows))
    io.open(eval_path, "w", encoding="utf-8", newline="\n").write(evaldoc)

    # ---- characterization ----------------------------------------------
    char_path = os.path.join(ROOT, "characterization.json")
    data = json.load(io.open(char_path, encoding="utf-8"))
    fresh = {
        "reading order: two-column fixture": rows[0]["skill"],
        "reading order: three-column fixture": rows[1]["skill"],
        "reading order: merged-table fixture": rows[2]["skill"],
        "reading order: paged-table fixture": rows[3]["skill"],
        "reading order: equations fixture": rows[4]["skill"],
        "table cells: merged-table fixture": rows[2]["cells"],
        "table cells: paged-table fixture": rows[3]["cells"],
        "OCR recovery: scanned fixture": rows[5]["skill"],
        "character recall: tracemonkey PLDI'09": real["tracemonkey"]["char_recall"],
        "character recall: attention (arXiv 1706.03762)": real["1706.03762"]["char_recall"],
    }
    if "2105.05233" in real:
        fresh["character recall: DDPM (arXiv 2105.05233)"] = real["2105.05233"]["char_recall"]
    for row in list(data["deviations_from_paper"]):
        target = row["target"]
        if target.startswith("character recall:") and target not in fresh:
            # The paper is no longer measured (its file could not be downloaded
            # completely); keep the claim out rather than freeze an old number.
            data["deviations_from_paper"].remove(row)
            continue
        if target not in fresh or fresh[target] is None:
            continue
        value = round(float(fresh[target]), 4)
        row["actual_value"] = value
        if row["metric"] == "exact_match":
            row["score"] = 1.0 if value >= 1.0 else value
        else:
            tolerance = row.get("tolerance") or 0.2
            row["score"] = round(max(0.0, 1 - abs(1.0 - value) / tolerance), 4)
    mean_score = sum(r["score"] for r in data["deviations_from_paper"]) / len(data["deviations_from_paper"])
    json.dump(data, io.open(char_path, "w", encoding="utf-8", newline="\n"),
              ensure_ascii=False, indent=2)

    print(f"synced: mean LCS {aggregate['skill_mean']:.3f}, cell accuracy {cell_accuracy:.3f}, "
          f"characterization mean {mean_score:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
