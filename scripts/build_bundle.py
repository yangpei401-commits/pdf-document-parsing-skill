"""Build the worker-format ARM bundle from this repository.

The bundle layout the evaluation worker accepts is easy to get wrong by hand —
three separate submissions were rejected for layout reasons before this script
existed. Everything it checks is a rule the worker enforces:

* ``arm_manifest.json`` at the root;
* ``traces/trace.jsonl`` (plural);
* at least one file under ``outputs/``;
* exactly one file under ``native_trace/``, credentials redacted;
* ``outputs/`` holds at most 50 files, each at most 500 KB, 2 MB in total, and
  only text resource types (no ``Dockerfile``-style build files).

    python3 scripts/build_bundle.py --out arm.zip --native-trace session.jsonl

Exit code 0 means the zip is worth uploading; 1 means it never will be.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile

MAX_OUTPUT_FILES = 50
MAX_FILE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
ALLOWED_EXTENSIONS = {".py", ".json", ".md", ".txt", ".yaml", ".yml", ".csv", ".tsv"}
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", ".github"}
# The trace is copied to traces/ at the root; keeping a second copy inside
# outputs/ only risks divergence and fails the resource-type check (.jsonl).
SKIP_TOP_LEVEL = {"trace"}
SKIP_EXTENSIONS = {".pyc", ".pyo"}
SECRET = re.compile(r"(asp_[A-Za-z0-9]{16,}"
                     r"|ghp_[A-Za-z0-9]{20,}"
                     r"|github_pat_[A-Za-z0-9_]{20,})")
# Regenerable artefacts are excluded so outputs/ stays inside the worker's cap.
# Regenerable corpus artefacts: make_corpus.py / evaluate.py recreate all three.
EXCLUDE_FROM_OUTPUTS = ("results/corpus/",)
EXCLUDE_NAMES = {"results/corpus/manifest.json", "results/result.json"}
# Extracted text from third-party papers: regenerable given the PDFs, and better
# left out of a redistribution. The space goes to tests/, which is what a reader
# needs to re-run anything.
EXCLUDE_PREFIXES = ("results/parsed/",)


def build(submission: str, out_zip: str, native_trace: str | None,
          verbose: bool = True) -> tuple[bool, list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []

    stage = tempfile.mkdtemp(prefix="pdfstruct-bundle-")
    outputs = os.path.join(stage, "outputs")
    traces = os.path.join(stage, "traces")
    os.makedirs(traces, exist_ok=True)

    def ignore(directory, names):
        skipped = set()
        for name in names:
            if name in SKIP_DIRS or os.path.splitext(name)[1] in SKIP_EXTENSIONS:
                skipped.add(name)
            elif not os.path.splitext(name)[1] and not os.path.isdir(
                    os.path.join(directory, name)):
                # Extensionless files (LICENSE, Dockerfile) are not accepted
                # Skill resources; they stay in the repository, not the bundle.
                skipped.add(name)
        return skipped

    shutil.copytree(submission, outputs, ignore=ignore)

    for relative in sorted(EXCLUDE_NAMES):
        target = os.path.join(outputs, relative.replace("/", os.sep))
        if os.path.exists(target):
            os.remove(target)
            notes.append(f"not copied into outputs/: {relative} (regenerable)")

    for prefix in EXCLUDE_PREFIXES:
        target = os.path.join(outputs, prefix.rstrip("/"))
        if os.path.isdir(target):
            shutil.rmtree(target)
            notes.append(f"not copied into outputs/: {prefix} (regenerable)")

    for name in SKIP_TOP_LEVEL:
        stale = os.path.join(outputs, name)
        if os.path.isdir(stale):
            shutil.rmtree(stale)
            notes.append(f"not copied into outputs/: {name}/ "
                         f"({'duplicate of traces/' if name == 'trace' else 'repository-only material'})")

    # Regenerable corpus artefacts are dropped: make_corpus.py recreates them.
    for relative in EXCLUDE_FROM_OUTPUTS:
        target = os.path.join(outputs, relative.rstrip("/"))
        if os.path.isdir(target):
            removed = 0
            for name in os.listdir(target):
                relative_name = f"{relative.rstrip('/')}/{name}"
                if (name.endswith(".pdf") or name.endswith(".truth.json")
                        or relative_name in EXCLUDE_NAMES):
                    os.remove(os.path.join(target, name))
                    removed += 1
            if removed:
                notes.append(f"dropped {removed} regenerable file(s) from outputs/{relative}")

    # .log is not an accepted resource type; rename and repoint the manifest.
    renamed: dict[str, str] = {}
    for base, dirs, names in os.walk(outputs):
        for name in names:
            if name.endswith(".log"):
                old_path = os.path.join(base, name)
                new_path = old_path[:-4] + ".txt"
                os.replace(old_path, new_path)
                old_rel = os.path.relpath(old_path, outputs).replace("\\", "/")
                new_rel = os.path.relpath(new_path, outputs).replace("\\", "/")
                renamed[old_rel] = new_rel
                notes.append(f"renamed {old_rel} -> {new_rel}")

    manifest_path = os.path.join(stage, "arm_manifest.json")
    manifest = json.load(io.open(os.path.join(submission, "arm_manifest.json"), encoding="utf-8"))
    manifest["trace"] = "traces/trace.jsonl"
    execution_block = manifest.get("execution") or {}
    for artifact in execution_block.get("artifacts") or []:
        path = artifact.get("path")
        if isinstance(path, str) and path in renamed:
            artifact["path"] = renamed[path]
    if isinstance(execution_block.get("log_path"), str) and \
            execution_block["log_path"].endswith(".log"):
        execution_block["log_path"] = execution_block["log_path"][:-4] + ".txt"
    with io.open(manifest_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)

    trace_source = os.path.join(submission, "trace", "trace.jsonl")
    if not os.path.exists(trace_source):
        errors.append("trace/trace.jsonl is missing from the submission tree")
    else:
        # The trace quotes the commands that were run, and those commands carry
        # credentials in their headers. Redact the trace as well, not only the
        # native conversation.
        raw_trace = io.open(trace_source, encoding="utf-8", errors="replace").read()
        redacted_trace = SECRET.sub("REDACTED", raw_trace)
        leaked = len(SECRET.findall(raw_trace))
        with io.open(os.path.join(traces, "trace.jsonl"), "w",
                     encoding="utf-8", newline="\n") as handle:
            handle.write(redacted_trace)
        if leaked:
            notes.append(f"trace redacted: {leaked} credential occurrence(s)")

    if native_trace and os.path.exists(native_trace):
        native_dir = os.path.join(stage, "native_trace")
        os.makedirs(native_dir, exist_ok=True)
        raw = io.open(native_trace, encoding="utf-8", errors="replace").read()
        redacted = SECRET.sub("REDACTED", raw)
        hits = len(SECRET.findall(raw))
        with io.open(os.path.join(native_dir, "session.jsonl"), "w",
                     encoding="utf-8", newline="\n") as handle:
            handle.write(redacted)
        notes.append(f"native_trace redacted: {hits} credential occurrence(s)")
    else:
        errors.append("no --native-trace supplied; the worker requires exactly one")

    # ---- enforce the worker's outputs rules ---------------------------
    files = []
    for base, dirs, names in os.walk(outputs):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            path = os.path.join(base, name)
            files.append((os.path.relpath(path, outputs).replace("\\", "/"),
                          os.path.getsize(path)))
    if len(files) > MAX_OUTPUT_FILES:
        errors.append(f"outputs/ has {len(files)} files, limit is {MAX_OUTPUT_FILES}")
    elif len(files) > MAX_OUTPUT_FILES - 6:
        notes.append(f"warning: outputs/ is at {len(files)} of {MAX_OUTPUT_FILES} files; "
                     "little headroom for new artefacts")
    total = 0
    for relative, size in files:
        total += size
        extension = os.path.splitext(relative)[1].lower()
        if extension not in ALLOWED_EXTENSIONS:
            errors.append(f"outputs/{relative}: unsupported resource type "
                          f"({extension or 'no extension'})")
        if size > MAX_FILE_BYTES:
            errors.append(f"outputs/{relative}: {size} bytes exceeds {MAX_FILE_BYTES}")
    if total > MAX_TOTAL_BYTES:
        errors.append(f"outputs/ totals {total} bytes, limit is {MAX_TOTAL_BYTES}")
    notes.append(f"outputs/: {len(files)} files, {total} bytes")

    # ---- the manifest's own pointers must resolve ---------------------
    execution = manifest.get("execution") or {}
    # Root-level members are resolvable too: traces/ lives beside outputs/.
    root_members = {"arm_manifest.json", "traces/trace.jsonl", "native_trace/session.jsonl"}
    resolvable = [path for path, _ in files] + sorted(root_members)
    log_path = execution.get("log_path")
    if log_path:
        candidates = [path for path, _ in files
                      if path == log_path or path.endswith("/" + log_path)]
        if not candidates:
            errors.append(f"execution.log_path {log_path!r} does not resolve under outputs/")
    for artifact in execution.get("artifacts") or []:
        path = artifact.get("path")
        if path and not any(candidate == path or candidate.endswith("/" + path)
                            for candidate in resolvable):
            errors.append(f"artifact {artifact.get('id')} path {path!r} does not resolve")

    if errors:
        shutil.rmtree(stage, ignore_errors=True)
        return False, errors, notes

    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for base, dirs, names in os.walk(stage):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in sorted(names):
                full = os.path.join(base, name)
                archive.write(full, os.path.relpath(full, stage).replace("\\", "/"))
    members = zipfile.ZipFile(out_zip).namelist()
    notes.append(f"zip: {len(members)} members, {os.path.getsize(out_zip)} bytes")

    required = {"arm_manifest.json": "arm_manifest.json" in members,
                "traces/trace.jsonl": "traces/trace.jsonl" in members,
                "outputs/*": any(m.startswith("outputs/") for m in members),
                "native_trace/*": sum(1 for m in members if m.startswith("native_trace/")) == 1}
    for label, present in required.items():
        if not present:
            errors.append(f"bundle is missing {label}")

    shutil.rmtree(stage, ignore_errors=True)
    return not errors, errors, notes


def verify(bundle: str) -> tuple[bool, list[str]]:
    """Check an existing zip against the same rules, without rebuilding it."""
    problems: list[str] = []
    if not os.path.exists(bundle):
        return False, [f"{bundle} does not exist"]
    try:
        archive = zipfile.ZipFile(bundle)
    except zipfile.BadZipFile:
        return False, [f"{bundle} is not a readable zip"]
    with archive:
        names = archive.namelist()
        files = [name for name in names if not name.endswith("/")]

        if "arm_manifest.json" not in files:
            problems.append("no arm_manifest.json at the root")
            manifest = {}
        else:
            try:
                manifest = json.loads(archive.read("arm_manifest.json").decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                problems.append(f"arm_manifest.json is not valid JSON: {exc}")
                manifest = {}

        if "traces/trace.jsonl" not in files:
            problems.append("no traces/trace.jsonl")

        outputs = [name for name in files if name.startswith("outputs/")]
        if not outputs:
            problems.append("nothing under outputs/")
        if len(outputs) > MAX_OUTPUT_FILES:
            problems.append(f"outputs/ has {len(outputs)} files (limit {MAX_OUTPUT_FILES})")
        total = 0
        for name in outputs:
            size = len(archive.read(name))
            total += size
            extension = os.path.splitext(name)[1].lower()
            if extension not in ALLOWED_EXTENSIONS:
                problems.append(f"{name}: unsupported resource type "
                                f"({extension or 'no extension'})")
            if size > MAX_FILE_BYTES:
                problems.append(f"{name}: {size} bytes exceeds {MAX_FILE_BYTES}")
        if total > MAX_TOTAL_BYTES:
            problems.append(f"outputs/ totals {total} bytes (limit {MAX_TOTAL_BYTES})")

        native = [name for name in files if name.startswith("native_trace/")]
        if len(native) != 1:
            problems.append(f"expected exactly one native_trace file, found {len(native)}")
        for name in native:
            payload = archive.read(name).decode("utf-8", "replace")
            leaked = [match for match in SECRET.findall(payload) if match != "REDACTED"]
            if leaked:
                problems.append(f"{name}: {len(leaked)} unredacted credential(s)")

        # manifest pointers
        relative_outputs = [name[len("outputs/"):] for name in outputs]
        root_members = {"traces/trace.jsonl", "arm_manifest.json"} | set(native)

        def resolves(path: str) -> bool:
            return any(candidate == path or candidate.endswith("/" + path)
                       for candidate in relative_outputs + sorted(root_members))

        execution = manifest.get("execution") or {}
        log_path = execution.get("log_path")
        if log_path and not resolves(log_path):
            problems.append(f"execution.log_path {log_path!r} does not resolve")
        for artifact in execution.get("artifacts") or []:
            if artifact.get("path") and not resolves(artifact["path"]):
                problems.append(f"artifact {artifact.get('id')} path "
                                f"{artifact['path']!r} does not resolve")

        # trace admission: paired calls, an artifact step that exists, a log anchor
        if "traces/trace.jsonl" in files:
            steps = []
            for index, line in enumerate(
                    archive.read("traces/trace.jsonl").decode("utf-8", "replace").splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    steps.append(json.loads(line))
                except json.JSONDecodeError:
                    problems.append(f"traces/trace.jsonl line {index} is not JSON")
            calls = {s.get("tool_call_id") for s in steps if s.get("step_type") == "tool_call"}
            results = {s.get("tool_call_id") for s in steps if s.get("step_type") == "tool_result"}
            if not (calls & results):
                problems.append("trace has no paired tool calls")
            artifacts = [s for s in steps if s.get("step_type") == "artifact"]
            if not any(resolves(s.get("artifact_path") or "") for s in artifacts):
                problems.append("no artifact step points at a file in the bundle")
            if log_path and log_path in relative_outputs:
                log_text = archive.read("outputs/" + log_path).decode("utf-8", "replace")
                anchored = any(
                    line.strip()[:80] in log_text
                    for s in steps for field in ("title", "body", "tool_output")
                    for line in (s.get(field) or "").splitlines()
                    if len(line.strip()) >= 12
                )
                if not anchored:
                    problems.append("no trace step text appears in the execution log")
    return not problems, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a worker-format ARM bundle.")
    parser.add_argument("--submission", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument("--out", required=True)
    parser.add_argument("--verify", default=None, metavar="ZIP",
                        help="check an existing bundle against the same rules")
    parser.add_argument("--native-trace", default=None,
                        help="raw agent session log (it is redacted before packaging)")
    args = parser.parse_args(argv)

    if args.verify:
        ok, problems = verify(args.verify)
        for problem in problems:
            print(f"FAIL: {problem}")
        print(f"{args.verify}: {'valid' if ok else 'rejected'}")
        return 0 if ok else 1

    ok, errors, notes = build(args.submission, args.out, args.native_trace)
    for note in notes:
        print(f"note: {note}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    print("bundle ready" if ok else "bundle rejected", "->", args.out)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
