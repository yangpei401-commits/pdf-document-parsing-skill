# Example case — parsing contract

This is the shape of an evaluation case. It is a demonstration input, not one of
the platform's fixed cases.

* `case_id` — echoed back in `result.json`.
* `task` — the instruction the agent must satisfy; free text.
* `output_contract` — the field names the grader reads out of `result.json`.
  They are matched against the parser's field registry, and a field that cannot
  be resolved deterministically is returned as `null` and listed under
  `unresolved` rather than filled with a guess.

Run it with:

```bash
python3 scripts/parse_pdf.py \
    --input /input/paper.pdf \
    --case examples/minimal_case/case.json \
    --out /app/output/result.json
```

Expected shape of a successful run (illustrative values, not real output):

```json
{
  "case_id": "example-tracemonkey",
  "status": "success",
  "fields": {
    "title": "Trace-based Just-in-Time Type Specialization for Dynamic Languages",
    "page_count": 14,
    "tables": [{"page": 7, "n_rows": 5, "n_cols": 2, "rows": [["..."]]}]
  },
  "unresolved": []
}
```
