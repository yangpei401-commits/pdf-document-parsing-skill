# Submission gates (learned the hard way)

This file records what the platform actually requires when a submission leaves this
repository. It exists because the same rules were discovered by trial and error,
each failure costing one submission attempt. Read this before any resubmission.

## The three gates, in the order they bite

### Gate 1 — the platform API does not deliver to the evaluation worker

`POST /api/attempts/{id}/bundle` followed by `POST /api/attempts/{id}/submit`
returns `200` and a fully valid bundle (`valid: true`, `completeness: 1.0`, zero
violations), and the attempt sits at `awaiting_receipt` indefinitely. When it
finally resolves, the verdict is:

> [Not evaluated - bundle missing] Your submission bundle never reached the
> evaluation worker, so nothing was scored.

The platform stores the bundle in platform storage; the Harbor worker that actually
grades this challenge never fetches it. The scoring strategy
(`llm_judge_topic_markdown`) is executed **by the worker**, so a platform-only
submission is never graded.

**Use the official CLI instead** — it uploads straight to the worker and reports a
`job_id`:

```bash
playground submit --challenge-id <ID> --bundle <zip> --trace <trace.json|jsonl>
```

The CLI is a zero-dependency npm tarball served at
`https://play.bohrium.com/packages/paper2arm-playground-cli-<ver>.tgz` (verify the
SHA256 published in `install.sh`). With no npm available, extract it and run
`node package/dist/index.js`.

A `job_id` in the response is the signal the worker has it. No `job_id`, no
grading.

### Gate 2 — the worker's bundle intake requires a specific shape

The CLI refuses a zip that lacks these members, before any request is made
(`workerBundleGaps` in the CLI source):

| Required | Note |
|---|---|
| `arm_manifest.json` | at the zip root |
| `traces/trace.jsonl` | **plural** `traces/`; a `trace/` directory is not accepted |
| at least one file under `outputs/` | |
| exactly one file under `native_trace/` | the agent's raw session |

`native_trace/` must carry the real session log. Redact credentials first —
session logs of an agent that ran `curl -H "Authorization: Bearer ..."` contain the
token verbatim.

### Gate 3 — `outputs/` is the Skill resource directory

`outputs/` is not a free-form artefact folder; it is scanned as Skill resources and
pre-checked:

* **at most 50 files** in total (56 was rejected);
* only accepted file types — `Dockerfile` was rejected as
  `unsupported Skill resource`;
* per the challenge contract: UTF-8 text, ≤500 KB each, ≤2 MB total, no symlinks.

Safe extensions: `.py`, `.json`, `.md`, `.txt`. Avoid `.log` and `.jsonl` in
`outputs/` — the real trace belongs in `traces/`, outside `outputs/`.

Rejected bundles cost no submission quota, and the verdict says so
(`不扣次数`). Resubmitting a rejected attempt itself is **not** allowed: the worker
answers `409 submission_conflict` ("already has a different submission"), so each
retry needs a fresh attempt.

## Checklist before submitting

1. `outputs/` ≤ 50 files, each ≤ 500 KB, total ≤ 2 MB, extensions in the safe set.
2. `outputs/` contains no build files (`Dockerfile`, lock files, archives).
3. Zip root: `arm_manifest.json`, `traces/trace.jsonl`, `outputs/…`,
   `native_trace/<exactly one file>`.
4. `arm_manifest.json`:
   * `trace` → `traces/trace.jsonl`;
   * `execution.log_path` points at a file that exists, and its extension is in the
     safe set (`.log` → use `.txt`);
   * every `execution.artifacts[].path` resolves either exactly or by trailing path
     under `outputs/`.
5. `native_trace/` redacted: `grep -c 'asp_' native_trace/*` returns only
   `asp_REDACTED`.
6. Submit through the CLI, and only with explicit approval.

## Process rules for the agent

These are the behavioural fixes for how the above went wrong:

1. **Never submit, upload, or trigger scoring without explicit approval.** Reading
   state is fine; changing it is not.
2. **Never call `POST /score`.** On this challenge it runs figure-based scoring and
   overwrites a good scorecard with zeros. `113182` was lost that way and is
   permanent.
3. **Learn the whole contract before the first write.** All three gates above were
   discoverable from the CLI source (`workerBundleGaps`) and the challenge text
   before any submission. Reading the checker costs minutes; each blind attempt
   costs an attempt.
4. **Batch the fixes.** Three separate format rejections (file count, unsupported
   type, wrong trace directory) should have been one pass against the checker's
   rules.
5. **Report before retrying**, not after: state what failed, what the fix is, and
   wait for the go-ahead.
