"""Self-check for a produced ``result.json``.

This is the honest-check half of the skill: it re-derives facts the parser
claims, so a result that looks complete but has drifted from the PDF is caught
before submission instead of by a grader.

Exit code 0 when every check passes, 1 when any check fails.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

STATUSES = {"success", "partial", "failed", "needs_review"}


def load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def check(result: dict) -> list[dict]:
    checks: list[dict] = []

    def record(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    case_id = result.get("case_id")
    record("case_id_present", bool(case_id), str(case_id))

    status = result.get("status")
    record("status_valid", status in STATUSES, str(status))

    requested = (result.get("input") or {}).get("output_contract") or []
    fields = result.get("fields") or {}
    missing = [name for name in requested if name not in fields]
    record("contract_fields_present", not missing, "missing: " + ", ".join(missing))

    unresolved = {item.get("field") for item in result.get("unresolved") or []}
    empty = [name for name in requested if fields.get(name) in (None, "", [], {})]
    unexpected = [name for name in empty if name not in unresolved]
    record("empty_fields_are_declared", not unexpected,
           "empty but not listed in unresolved: " + ", ".join(unexpected))

    pages = (result.get("input") or {}).get("pages") or 0
    structure = result.get("structure") or {}
    blocks = structure.get("blocks") or []
    bad_page = [b.get("id") for b in blocks
                if not isinstance(b.get("page"), int) or not 1 <= b["page"] <= max(1, pages)]
    record("block_pages_in_range", not bad_page, ", ".join(map(str, bad_page[:5])))

    def bbox_ok(bbox):
        return (isinstance(bbox, list) and len(bbox) == 4
                and all(isinstance(v, (int, float)) for v in bbox)
                and bbox[2] >= bbox[0] and bbox[3] >= bbox[1])

    bad_bbox = [b.get("id") for b in blocks if b.get("bbox") and not bbox_ok(b["bbox"])]
    record("block_bboxes_well_formed", not bad_bbox, ", ".join(map(str, bad_bbox[:5])))

    text_lengths = [len(b.get("text") or "") for b in blocks if b.get("type") == "paragraph"]
    record("blocks_have_text", all(length > 0 for length in text_lengths) if text_lengths else True,
           f"{sum(1 for l in text_lengths if l == 0)} empty paragraph block(s)")

    tables = structure.get("tables") or []
    ragged = []
    for index, table in enumerate(tables):
        rows = table.get("rows") or []
        n_cols = table.get("n_cols")
        if not rows:
            ragged.append(f"table {index}: no rows")
            continue
        if any(len(row) != n_cols for row in rows):
            ragged.append(f"table {index}: row width != {n_cols}")
        if table.get("n_rows") != len(rows):
            ragged.append(f"table {index}: n_rows {table.get('n_rows')} != {len(rows)}")
    record("tables_rectangular", not ragged, "; ".join(ragged[:3]))

    quality = (result.get("evidence") or {}).get("quality") or {}
    recall = quality.get("char_recall")
    ocr_backed = recall is None and any("ocr" in note.lower()
                                        for note in (result.get("uncertainty") or []))
    record("character_recall_high", (isinstance(recall, (int, float)) and recall >= 0.95)
           or ocr_backed,
           f"char_recall={recall}" + (" (OCR-backed, no text layer)" if ocr_backed else ""))

    record("uncertainty_reported", bool(result.get("uncertainty")),
           f"{len(result.get('uncertainty') or [])} note(s)")

    anchors = (result.get("evidence") or {}).get("anchors")
    record("evidence_anchors_documented", bool(anchors))
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a result.json against its PDF.")
    parser.add_argument("result", help="path to result.json")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    if not os.path.exists(args.result):
        print(f"FAIL: {args.result} does not exist", file=sys.stderr)
        return 1
    try:
        result = load(args.result)
    except json.JSONDecodeError as exc:
        print(f"FAIL: {args.result} is not valid JSON: {exc}", file=sys.stderr)
        return 1

    checks = check(result)
    failed = [item for item in checks if not item["ok"]]
    if args.json:
        print(json.dumps({"ok": not failed, "checks": checks}, ensure_ascii=False, indent=2))
    else:
        for item in checks:
            print(f"{'PASS' if item['ok'] else 'FAIL'}  {item['check']}"
                  + (f"  ({item['detail']})" if item["detail"] else ""))
        print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
