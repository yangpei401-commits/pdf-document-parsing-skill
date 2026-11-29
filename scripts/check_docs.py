"""Fail when the numbers in the prose drift from the measured artefacts.

The README, references/EVAL.md and characterization.json all quote measurements
that live in results/summary.json and results/corpus/eval_report.json. Keeping
them in step by hand has already gone wrong once, so this checks it mechanically.

    python3 scripts/check_docs.py            # exit 1 on any mismatch
"""

from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _load(relative):
    path = os.path.join(ROOT, relative)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def check() -> list[str]:
    problems: list[str] = []
    summary = _load("results/summary.json")
    report = _load("results/corpus/eval_report.json")
    if summary is None or report is None:
        return ["results/summary.json or results/corpus/eval_report.json is missing; "
                "run `python3 src/reproduce.py --out results` first"]

    aggregate = summary.get("benchmark") or {}
    cases = {case["case_id"]: case for case in report.get("cases") or []}
    expected = {
        "mean skill": f"{aggregate.get('skill_mean', 0):.3f}",
        "mean baseline": f"{aggregate.get('stream_spaced_mean', 0):.3f}",
    }
    for name, case in cases.items():
        order = (case.get("reading_order") or {}).get("skill")
        if order is not None:
            expected[f"{name} skill"] = f"{order:.3f}"

    documents = {
        "README.md": open(os.path.join(ROOT, "README.md"), encoding="utf-8").read(),
        "references/EVAL.md": open(os.path.join(ROOT, "references", "EVAL.md"),
                                   encoding="utf-8").read(),
    }

    for label, value in expected.items():
        for name, text in documents.items():
            if value not in text:
                problems.append(f"{name} does not mention {label} = {value}")

    readme = documents["README.md"]
    for record in summary.get("real_pdfs") or []:
        if not record.get("ok"):
            continue
        recall = f"{record['char_recall']:.3f}"
        seconds = f"{record['seconds']:.2f} s"
        if recall not in readme:
            problems.append(f"README.md does not mention {record['pdf']} recall {recall}")
        if seconds not in readme:
            problems.append(f"README.md does not mention {record['pdf']} time {seconds}")
        if record["pdf"].replace(".pdf", "") == "2105.05233":
            problems.append("README.md still lists a paper whose download was incomplete")

    characterization = _load("characterization.json") or {}
    deviations = characterization.get("deviations_from_paper") or []
    for row in deviations:
        target = row.get("target", "")
        match = re.match(r"reading order: (\w[\w-]*)", target)
        if not match:
            continue
        case_name = match.group(1).replace("-", "_")
        case = cases.get(case_name)
        if case is None:
            continue
        measured = (case.get("reading_order") or {}).get("skill")
        if measured is None:
            continue
        if abs(float(row.get("actual_value", -1)) - measured) > 0.002:
            problems.append(f"characterization {target}: {row.get('actual_value')} "
                            f"but the report measured {measured}")
    return problems


def main() -> int:
    problems = check()
    for problem in problems:
        print(f"MISMATCH: {problem}")
    print("documentation matches the measurements" if not problems else
          f"{len(problems)} mismatch(es)")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
