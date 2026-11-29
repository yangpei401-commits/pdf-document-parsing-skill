# Output contract

`case.json` decides what the answer must contain. This skill reads the contract
and fills it by name; it never invents a field.

## Recognised contract shapes

All four forms are accepted as `output_contract`:

```json
["title", "authors", "tables"]
{"title": "the paper title", "tables": "all tables as rows"}
{"fields": ["title", "tables"]}
"title, authors, tables"
```

A list of objects is also accepted when each item names itself with `name`,
`field`, `key` or `id`.

## Field registry

| Canonical | Aliases | Returns |
|---|---|---|
| `title` | `paper_title`, `document_title` | string or `null` |
| `authors` | `author`, `byline`, `creators` | string or `null` |
| `affiliations` | `institutions`, `organizations` | list of strings |
| `abstract` | `summary` | string |
| `keywords` | `key_terms`, `index_terms` | list of strings |
| `sections` | `headings`, `outline`, `toc`, `section_titles` | list of `{title, level, number, page, bbox}` |
| `full_text` | `text`, `body`, `content`, `plain_text` | string, reading order, **includes tables and formulas** |
| `tables` | `table`, `table_data`, `tabular` | list of tables with `rows`, spans, `markdown` |
| `figures` | `images`, `figure_captions`, `captions` | list of `{page, bbox, caption, label}` |
| `formulas` | `equations`, `math` | list of `{page, bbox, number, text, latex_guess, confidence}` |
| `references` | `bibliography`, `citations`, `works_cited` | list of `{label, text, page, bbox}` |
| `footnotes` | `notes` | list of `{page, bbox, text}` |
| `page_count` | `num_pages`, `pages` | integer |
| `metadata` | `info`, `properties` | object |
| `doi` | `digital_object_identifier` | string or `null` |
| `year` | `publication_year` | integer or `null` |
| `columns` | `column_count` | per-page column count |
| `reading_order` | `block_order` | per-page block-id order |

An unknown name is matched by token overlap (`tables_markdown` → `tables`). If
nothing scores at least 0.5, the field is returned `null` and listed under
`unresolved` with `"reason": "no extractor is registered for this field name"`.

## Filling rules

1. **Filled** — a deterministic extractor produced a non-empty value.
2. **`null` + `unresolved`** — nothing matched, or the value would require
   judgement (a translation, a free-form answer, a computed statistic). The entry
   carries `resolved_to`, `reason` and `suggested_action`; read the structure and
   answer from it.
3. **Never guessed.** There is no fallback that fills a field with "something
   plausible". A wrong value under a contract field is the failure this design
   exists to prevent.

## Result envelope

Every run writes the same envelope, whatever the outcome:

```jsonc
{
  "case_id": "<from case.json, else input filename>",
  "status": "success|partial|failed|needs_review",
  "task": "<task.md or case task>",
  "input": {"path", "pages", "backend", "output_contract"},
  "fields": { "<contract field>": <value> },
  "unresolved": [ {"field", "resolved_to", "reason", "suggested_action"} ],
  "structure": {"document", "layout", "outline", "blocks", "tables", "figures", "formulas", "references"},
  "evidence": {"anchors", "quality", "diagnostics"},
  "uncertainty": ["..."],
  "runtime": {"skill", "version", "elapsed_s", "python", "platform"},
  "error": "<only when status=failed>"
}
```

`status` is derived, not asserted: `success` needs `char_recall ≥ 0.95` and no
unresolved fields; `partial` covers `char_recall ≥ 0.6` or unresolved fields;
below that it is `needs_review`. A hard failure is `failed` and keeps the error
text.

## Anchors

* `page` is **1-based**.
* `bbox` is `[x0, y0, x1, y1]` in PDF points with a **top-left origin**, matching
  what a page image shows.
* A bbox always satisfies `x1 ≥ x0` and `y1 ≥ y0`; `selfcheck` enforces it.
