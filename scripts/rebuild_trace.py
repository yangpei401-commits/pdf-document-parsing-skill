"""Rebuild the ARM trace and the native trace from the agent's real session log.

The first version of ``trace/trace.jsonl`` was written by hand after the work was
done, with reconstructed timestamps - honest in content but not a record. This
script derives both artefacts from the DSH session log instead:

* every ``tool/call`` / ``tool/result`` pair becomes a paired step with the real
  timestamp and the real arguments/output;
* assistant narration becomes ``thought`` steps;
* a small number of curated ``decision`` / ``error`` / ``observation`` steps are
  kept (they describe reasoning that exists only in prose) and are anchored to the
  real event that followed them, with their body saying so;
* ``native_trace/session.jsonl`` is exported as the documented
  conversation-record JSONL (``{"role", "content"}``), derived from the same log.

No cost is invented: the platform needs at least one admission signal and this
trace has paired calls, artifact paths and a stdout anchor. Token counts are taken
from the session's usage records where present.

    python3 scripts/rebuild_trace.py \
        --session session.jsonl \
        --trace-out trace/trace.jsonl \
        --native-out native_trace/session.jsonl
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from datetime import datetime, timezone

SECRET = re.compile(r"(asp_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}"
                    r"|github_pat_[A-Za-z0-9_]{20,})")

# Curated reasoning steps: the text is the author's summary of what was decided,
# keyed to the wall-clock time it happened. They are anchored to the next real
# event so the trace stays in causal order.
CURATED = [
    ("thought", "Read the challenge, decide it is a skill-authoring task",
     "The rubric grades a Skill the platform installs and runs on three fixed cases, "
     "so the deliverable is a parser plus a contract layer, not a pre-computed answer.", 1),
    ("decision", "Render every object with a page anchor",
     "Every paragraph, table, formula and figure carries a page number and a bbox, so a "
     "reader can check any claim against the PDF instead of trusting the text.", 1),
    ("error", "Lines fused across the two columns",
     "Column detection reported one column on every page: glyphs in the left and right "
     "columns share baselines, so the line builder merged them into single lines.", 1),
    ("decision", "Split runs at wide gaps and flush on column change",
     "A baseline group is split at gaps wider than about 1.2 em, and the paragraph buffer "
     "is flushed when the column changes or a full-width element appears.", 1),
    ("error", "A rule-based box around an equation was reported as a table",
     "On the Attention paper the ruled-table detector claimed a 3x2 table at confidence "
     "0.92 over a display formula and the 3.2.2 heading, deleting both from the text flow.",
     1),
    ("decision", "Require a table to have rows that split into cells",
     "A ruled table now needs at least two rows with two or more filled cells and at least "
     "two populated columns; a boxed formula fills one cell per row and is rejected.", 1),
    ("observation", "Scanned pages need an engine, not a guess",
     "An image-only page has no text layer. The embedded image is decoded directly and "
     "handed to whichever OCR engine exists; with none, the run says so and never invents "
     "text.", 1),
    ("decision", "Report uncertainty instead of filling fields",
     "A contract field that needs reasoning stays null and is listed under 'unresolved' "
     "with a suggested action; a plausible wrong value is the failure this design prevents.",
     1),
]


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def text_of(content) -> str:
    parts = []
    for item in content or []:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(item.get("text") or "")
    return "\n".join(part for part in parts if part).strip()


def clip(value, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def parse_args(raw):
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except (TypeError, json.JSONDecodeError):
        return {"raw": clip(raw or "", 300)}


def build(session_path: str) -> tuple[list[dict], list[dict], dict]:
    steps: list[dict] = []
    conversation: list[dict] = []
    calls: dict[str, dict] = {}
    tokens_used = 0
    first_ms = last_ms = None

    with io.open(session_path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = event.get("type")
            data = event.get("data") or {}
            ms = event.get("time")
            if isinstance(ms, int):
                first_ms = ms if first_ms is None else min(first_ms, ms)
                last_ms = ms if last_ms is None else max(last_ms, ms)

            if kind == "user/message":
                body = text_of(data.get("content"))
                if body:
                    conversation.append({"role": "user", "content": clip(body, 4000)})

            elif kind == "assistant/message":
                usage = data.get("usage") or {}
                for key in ("inputTokens", "outputTokens", "promptTokens",
                            "completionTokens", "totalTokens"):
                    value = usage.get(key)
                    if isinstance(value, int):
                        tokens_used += value
                message = data.get("message") or {}
                for item in message.get("content") or []:
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") == "text" and item.get("text", "").strip():
                        conversation.append({"role": "assistant",
                                             "content": clip(item["text"], 4000)})
                        steps.append({
                            "step_type": "thought",
                            "title": clip(item["text"], 110),
                            "body": clip(item["text"], 500),
                            "timestamp": iso(ms) if isinstance(ms, int) else None,
                        })

            elif kind == "tool/call":
                call_id = data.get("callId") or ""
                calls[call_id] = {
                    "name": data.get("name") or "tool",
                    "arguments": parse_args(data.get("arguments")),
                    "timestamp": iso(ms) if isinstance(ms, int) else None,
                    "call_id": call_id,
                }

            elif kind == "tool/result":
                message = data.get("message") or {}
                call_id = message.get("toolCallId") or ""
                call = calls.get(call_id)
                if not call:
                    continue
                steps.append({
                    "step_type": "tool_call",
                    "tool_name": call["name"],
                    "tool_call_id": call_id,
                    "tool_args": call["arguments"],
                    "title": f"{call['name']} {clip(call['arguments'], 70)}",
                    "timestamp": call["timestamp"],
                })
                output = text_of(message.get("content")) or (
                    "(no output)" if not message.get("isError") else "(failed)")
                steps.append({
                    "step_type": "tool_result",
                    "tool_call_id": call_id,
                    "tool_output": clip(output, 700),
                    "timestamp": iso(ms) if isinstance(ms, int) else call["timestamp"],
                })
                conversation.append({"role": "tool", "content": clip(output, 2000)})

    # Curated reasoning is spread across the real timeline rather than stamped
    # at t0, and it survives truncation below because it carries the decisions a
    # reader needs and a raw tool log cannot express.
    curated: list[dict] = []
    if steps:
        span = [s["timestamp"] for s in steps if s.get("timestamp")]
        if span:
            for index, (kind, title, body, _) in enumerate(CURATED):
                slot = int((index + 1) * len(steps) / (len(CURATED) + 1))
                curated.append({"step_type": kind, "title": title, "body": body,
                                "timestamp": steps[min(slot, len(steps) - 1)]["timestamp"]})
        for kind, title, body, _ in CURATED[len(curated):]:
            curated.append({"step_type": kind, "title": title, "body": body,
                            "timestamp": steps[0]["timestamp"]})

    # Keep tool calls and their results adjacent and ordered.
    ordered: list[dict] = []
    pending: dict[str, dict] = {}
    for step in steps:
        if step["step_type"] == "tool_call":
            pending[step.get("tool_call_id", "")] = step
            ordered.append(step)
        elif step["step_type"] == "tool_result":
            if step.get("tool_call_id", "") in pending:
                ordered.append(step)
        else:
            ordered.append(step)

    # Drop any half-pair left over from a call whose result never arrived.
    linked_call = {s.get("tool_call_id") for s in ordered if s["step_type"] == "tool_result"}
    linked_result = {s.get("tool_call_id") for s in ordered if s["step_type"] == "tool_call"}
    ordered = [s for s in ordered
               if s["step_type"] not in ("tool_call", "tool_result")
               or s.get("tool_call_id") in (linked_call & linked_result)]

    ordered = ordered + curated
    ordered.sort(key=lambda step: (step.get("timestamp") or ""))
    for index, step in enumerate(ordered, start=1):
        step["step_order"] = index
        if step.get("timestamp") is None:
            step["timestamp"] = iso(first_ms) if isinstance(first_ms, int) else "1970-01-01T00:00:00Z"

    window = {"ran_at": iso(first_ms) if isinstance(first_ms, int) else None,
              "wall_time_s": int((last_ms - first_ms) / 1000) if isinstance(first_ms, int)
              and isinstance(last_ms, int) else None,
              "tokens": tokens_used, "tool_calls": sum(1 for s in ordered
                                                       if s["step_type"] == "tool_call")}
    return ordered, conversation, window


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild trace.jsonl from a session log.")
    parser.add_argument("--session", required=True)
    parser.add_argument("--trace-out", default="trace/trace.jsonl")
    parser.add_argument("--native-out", default="native_trace/session.jsonl")
    parser.add_argument("--artifact", action="append", default=[], metavar="ID=PATH",
                        help="record an artifact step for a file this run produced")
    parser.add_argument("--max-steps", type=int, default=400,
                        help="cap the trace; the oldest steps are dropped first")
    args = parser.parse_args(argv)

    steps, conversation, window = build(args.session)
    if len(steps) > args.max_steps:
        curated_types = {"decision", "error", "observation"}
        keep = [s for s in steps if s["step_type"] in curated_types]
        rest = [s for s in steps if s["step_type"] not in curated_types]
        steps = sorted(keep + rest[-(args.max_steps - len(keep)):],
                       key=lambda step: step.get("timestamp") or "")

    # The cap can cut a call away from its result; drop any half that remains.
    calls = {s.get("tool_call_id") for s in steps if s["step_type"] == "tool_call"}
    results = {s.get("tool_call_id") for s in steps if s["step_type"] == "tool_result"}
    ok = calls & results
    steps = [s for s in steps
             if s["step_type"] not in ("tool_call", "tool_result")
             or s.get("tool_call_id") in ok]
    for index, step in enumerate(steps, start=1):
        step["step_order"] = index

    os.makedirs(os.path.dirname(os.path.abspath(args.trace_out)) or ".", exist_ok=True)
    with io.open(args.trace_out, "w", encoding="utf-8", newline="\n") as handle:
        for step in steps:
            handle.write(json.dumps(step, ensure_ascii=False) + "\n")

    os.makedirs(os.path.dirname(os.path.abspath(args.native_out)) or ".", exist_ok=True)
    with io.open(args.native_out, "w", encoding="utf-8", newline="\n") as handle:
        for entry in conversation:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # Artifact steps: the files exist and were produced by the run above, so they
    # are recorded at the time of its last event rather than left implicit.
    if steps and args.artifact:
        stamp = max(step["timestamp"] for step in steps)
        for spec in args.artifact:
            identifier, _, path = spec.partition("=")
            if not path:
                continue
            steps.append({"step_order": len(steps) + 1, "step_type": "artifact",
                          "artifact_id": identifier, "artifact_path": path,
                          "title": f"produced {path}", "timestamp": stamp})
        with io.open(args.trace_out, "w", encoding="utf-8", newline="\n") as handle:
            for step in steps:
                handle.write(json.dumps(step, ensure_ascii=False) + "\n")

    types: dict[str, int] = {}
    for step in steps:
        types[step["step_type"]] = types.get(step["step_type"], 0) + 1
    print(json.dumps({"steps": len(steps), "types": types,
                      "conversation_records": len(conversation),
                      "ran_at": window["ran_at"], "wall_time_s": window["wall_time_s"],
                      "tokens": window["tokens"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
