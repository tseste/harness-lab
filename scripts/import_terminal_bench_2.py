#!/usr/bin/env python3
"""Rebuild or check the adapted Terminal-Bench 2.0 subset from a local Git clone."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tomllib


BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"
INDEX = Path("index/terminal-bench-2.json")
ID = "terminal-bench-2"
SOURCE = "https://github.com/harbor-framework/terminal-bench-2"
REVISION = "2fd12b88aafdd04a52c298e3940bcb189f9766d6"
SCORING = "Binary task score. Completion requires all upstream checks to pass."
GRADING = {"mode": "data-only", "groups": ["f2p"]}
TASKS = {
    "regex-log": {
        "family": "log-parsing",
        "area": "engineering",
        "domain": "log-analysis",
        "task_type": "regular-expression",
        "perspectives": ["implementation", "data-processing"],
    },
    "raman-fitting": {
        "family": "spectroscopy",
        "area": "science",
        "domain": "scientific-computing",
        "task_type": "curve-fitting",
        "perspectives": ["data-processing", "scientific-computing"],
    },
    "constraints-scheduling": {
        "family": "calendar-scheduling",
        "area": "agentic-workflows",
        "domain": "personal-assistant",
        "task_type": "constraint-satisfaction",
        "perspectives": ["planning", "scheduling"],
    },
}
INPUTS = {
    "regex-log": (),
    "raman-fitting": ("task-deps/graphene.dat",),
    "constraints-scheduling": (
        "inputs/alice_calendar.ics",
        "inputs/bob_calendar.ics",
        "inputs/carol_calendar.ics",
    ),
}


def sha256(contents):
    return hashlib.sha256(contents).hexdigest()


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def pinned_blob(clone, path):
    return subprocess.check_output(["git", "-C", str(clone), "show", f"{REVISION}:{path}"])


def import_task(clone, task_id, metadata, license_bytes):
    # Read only the pinned Git blobs, even if the clone has local changes.
    upstream = {name: pinned_blob(clone, f"{task_id}/{name}") for name in (
        "instruction.md", "task.toml", "environment/Dockerfile", "tests/test.sh", "tests/test_outputs.py",
        *(f"environment/{name}" for name in INPUTS[task_id]),
    )}
    original = tomllib.loads(upstream["task.toml"].decode("utf-8"))
    authors = ", ".join(author["name"] for author in original["task"]["authors"])

    prompt = (upstream["instruction.md"].replace(b"under `/app`", b"in the workspace")
              .replace(b"/app/", b""))
    verifier = (upstream["tests/test_outputs.py"].replace(b'Path("/app")', b'Path(".")')
                .replace(b"/app/", b"").replace(b"under /app", b"in the workspace"))
    adaptation = "Adapted from Terminal-Bench 2.0 for paths relative to the Harness Lab workspace."
    notice = (
        f"Terminal-Bench 2.0 / {task_id}\n"
        f"Upstream task author(s): {authors}\n"
        f"Upstream source: {SOURCE}/tree/{REVISION}/{task_id}\n"
        "Licensed under the Apache License, Version 2.0. See LICENSE.\n\n"
        f"{adaptation}\n"
        "Harness Lab runs the original pytest assertions in its data-only verifier. "
        "Reward is 1 when every upstream check passes and 0 otherwise. "
        "The original Dockerfile and task metadata are retained for provenance.\n"
    )
    files = {
        "LICENSE": license_bytes,
        "NOTICE": notice.encode("utf-8"),
        "grading.json": json_bytes(GRADING),
        "prompt.md": f"<!-- {adaptation} -->\n\n".encode("utf-8") + prompt,
        "upstream/task.toml": upstream["task.toml"],
        "upstream/Dockerfile": upstream["environment/Dockerfile"],
        "verifier/test_f2p.py": f"# {adaptation}\n".encode("utf-8") + verifier,
    }
    for name in INPUTS[task_id]:
        files[f"workspace/{Path(name).name}"] = upstream[f"environment/{name}"]
    if not INPUTS[task_id]:
        files["workspace/.gitkeep"] = b""

    files["provenance.json"] = json_bytes({
        "repository": SOURCE,
        "revision": REVISION,
        "original_id": task_id,
        "upstream_path": task_id,
        "license": "Apache-2.0",
        "upstream_files": [
            {"path": "LICENSE", "sha256": sha256(license_bytes)},
            *({"path": f"{task_id}/{name}", "sha256": sha256(contents)}
              for name, contents in sorted(upstream.items())),
        ],
        "adaptations": [
            "Use workspace-relative task and verifier paths in place of /app paths.",
            "Copy Docker environment inputs into the task workspace without changing their bytes.",
            "Run the upstream pytest suite under Harness Lab's data-only verifier and retain binary pass-all scoring.",
        ],
        "files": [{"path": name, "sha256": sha256(contents)} for name, contents in sorted(files.items())],
    })

    # Match Harness Lab's fingerprint of the full task inventory.
    digests = {name: sha256(contents) for name, contents in files.items()}
    row = {
        **metadata,
        "id": task_id,
        "original_id": task_id,
        "difficulty": original["metadata"]["difficulty"],
        "split": None,
        "runtime": "Harness Lab workspace with data-only pytest grading",
        "grader": GRADING["mode"],
        "sha256": sha256(json.dumps(digests, sort_keys=True).encode("utf-8")),
    }
    return {Path(task_id, name): contents for name, contents in files.items()}, row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clone", type=Path, help="Local Terminal-Bench 2.0 clone containing the pinned revision")
    parser.add_argument("--check", action="store_true", help="Compare generated bytes without writing files")
    args = parser.parse_args(argv)
    license_bytes = pinned_blob(args.clone, "LICENSE")
    files = {}
    rows = []
    for task_id, metadata in TASKS.items():
        task_files, row = import_task(args.clone, task_id, metadata, license_bytes)
        files.update(task_files)
        rows.append(row)
    files[INDEX] = json_bytes({
        "id": ID, "source": SOURCE, "revision": REVISION, "coverage": "subset", "scoring": SCORING, "tasks": rows,
    })

    if args.check:
        ignored = {".git", "__pycache__", ".pytest_cache"}
        changed = []
        for path, contents in files.items():
            local = BENCHMARKS / path
            if local.is_symlink() or not local.is_file() or local.read_bytes() != contents:
                changed.append(str(path))
        for task_id in TASKS:
            for local in sorted((BENCHMARKS / task_id).rglob("*")):
                path = local.relative_to(BENCHMARKS)
                if ignored.intersection(path.parts) or path in files:
                    continue
                if local.is_symlink() or not local.is_dir():
                    changed.append(str(path))
        if changed:
            parser.exit(1, "Import differs: " + ", ".join(changed) + "\n")
        return

    for path, contents in files.items():
        destination = BENCHMARKS / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(contents)


if __name__ == "__main__":
    main()
