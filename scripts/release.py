"""One command to cut a submission: refresh the trace, build, verify, scan.

The trace went stale three times because refreshing it was a separate chore that
had to be remembered before every build. This script makes it impossible to forget:
it decompresses the live session, rebuilds both trace artefacts from it, builds the
bundle, verifies it against the worker's rules and scans it for credentials.

    python3 scripts/release.py --challenge-id <ID>

Exit code 0 means the zip is worth uploading. Nothing is submitted here.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SECRET = re.compile(r"(asp_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}"
                    r"|github_pat_[A-Za-z0-9_]{20,})")
ARTIFACTS = ("--artifact", "summary=results/summary.json",
             "--artifact", "eval-report=results/corpus/eval_report.json",
             "--artifact", "skill-md=SKILL.md")


def find_session() -> str | None:
    """Newest DSH session log for this workspace, if one can be read."""
    home = os.path.expanduser("~")
    base = os.path.join(home, ".dsh", "sessions")
    if not os.path.isdir(base):
        return None
    best = None
    for workspace in os.listdir(base):
        candidate = os.path.join(base, workspace)
        if not os.path.isdir(candidate):
            continue
        for name in os.listdir(candidate):
            log = os.path.join(candidate, name, "session.v4.jsonl.zstd")
            if os.path.exists(log):
                stamp = os.path.getmtime(log)
                if best is None or stamp > best[0]:
                    best = (stamp, log)
    return best[1] if best else None


def decompress(log: str, out: str) -> bool:
    try:
        import zstandard
    except ImportError:
        print("note: zstandard is not installed; keeping the existing trace")
        return False
    import zstandard
    dctx = zstandard.ZstdDecompressor()
    with open(log, "rb") as handle:
        data = io.TextIOWrapper(dctx.stream_reader(handle), encoding="utf-8",
                                errors="replace").read()
    with io.open(out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(data)
    print(f"session: {len(data)} bytes from {os.path.basename(log)}")
    return True


def run(argv: list[str]) -> int:
    completed = subprocess.run(argv, cwd=ROOT)
    return completed.returncode


def scan(bundle: str) -> list[str]:
    hits = []
    with zipfile.ZipFile(bundle) as archive:
        for name in archive.namelist():
            text = archive.read(name).decode("utf-8", "ignore")
            for match in SECRET.findall(text):
                if match != "REDACTED":
                    hits.append(f"{name}: {match[:6]}...")
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cut a submission end to end.")
    parser.add_argument("--challenge-id", default=os.environ.get("DSH_CHALLENGE_ID", ""))
    parser.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "arm.zip"))
    parser.add_argument("--native-trace", default=None)
    args = parser.parse_args(argv)

    work = tempfile.mkdtemp(prefix="pdfstruct-release-")
    session = find_session()
    native = args.native_trace
    if session and decompress(session, os.path.join(work, "session.jsonl")):
        native = os.path.join(work, "native_session.jsonl")
        code = run([sys.executable, "scripts/rebuild_trace.py",
                    "--session", os.path.join(work, "session.jsonl"),
                    "--trace-out", "trace/trace.jsonl",
                    "--native-out", native,
                    "--max-steps", "1800", *ARTIFACTS])
        if code != 0:
            print("trace rebuild failed", file=sys.stderr)
            return code

        # Keep the repository copy clean too: the trace quotes the commands that
        # were run, credentials included.
        trace_path = os.path.join(ROOT, "trace", "trace.jsonl")
        if os.path.exists(trace_path):
            raw = io.open(trace_path, encoding="utf-8", errors="replace").read()
            cleaned = SECRET.sub("REDACTED", raw)
            if cleaned != raw:
                with io.open(trace_path, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(cleaned)
                print("trace: source copy redacted")

    build = [sys.executable, "scripts/build_bundle.py", "--out", args.out]
    if native:
        build += ["--native-trace", native]
    if run(build) != 0:
        return 1

    if run([sys.executable, "scripts/build_bundle.py", "--out", args.out,
            "--verify", args.out]) != 0:
        return 1

    hits = scan(args.out)
    if hits:
        for hit in hits:
            print(f"FAIL: credential in bundle -> {hit}", file=sys.stderr)
        return 1
    print(json.dumps({"bundle": args.out, "ready": True,
                      "challenge_id": args.challenge_id,
                      "bytes": os.path.getsize(args.out)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
