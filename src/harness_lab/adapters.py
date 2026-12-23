"""Reconstruct the indexed task layouts from pinned upstream file bytes."""
import json
import re
import tomllib


TERMINAL_ADAPTATION = "Adapted from Terminal-Bench 2.0 for paths relative to the Harness Lab workspace."


def _relative_path(value):
    if not isinstance(value, str) or any(
        not re.fullmatch(r"[a-zA-Z0-9._-]+", part) or part.endswith(".")
        or re.fullmatch(r"(?i:aux|con|nul|prn|com[1-9]|lpt[1-9])", part.partition(".")[0])
        or part.lower() in {".git", ".pytest_cache", "__pycache__"}
        for part in value.split("/")
    ):
        raise ValueError(f"Unsafe manifest path: {value!r}")
    return value


def _pins(manifest, key):
    rows = manifest.get(key)
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Missing manifest file list: {key}")
    files = {}
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"Invalid manifest file entry: {row!r}")
        path, digest = _relative_path(row.get("path")), row.get("sha256")
        if path.lower() in seen or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"Invalid manifest file pin: {path}")
        seen.add(path.lower())
        files[path] = digest
    return files


def _terminal_files(manifest, upstream_path, fetch):
    pins = _pins(manifest, "upstream_files")
    prefix = upstream_path + "/"
    required = ("instruction.md", "task.toml", "environment/Dockerfile", "tests/test_outputs.py")
    if ("LICENSE" not in pins or any(prefix + name not in pins for name in required)
            or any(path != "LICENSE" and not path.startswith(prefix) for path in pins)):
        raise ValueError("Invalid Terminal-Bench upstream file list")
    license_bytes = fetch("LICENSE", pins["LICENSE"])
    upstream = {path.removeprefix(prefix): fetch(path, digest) for path, digest in pins.items()
                if path.removeprefix(prefix) in required or path.startswith(prefix + "environment/")}
    metadata = tomllib.loads(upstream["task.toml"].decode("utf-8"))
    try:
        authors = ", ".join(author["name"] for author in metadata["task"]["authors"])
    except (KeyError, TypeError) as error:
        raise ValueError("Invalid Terminal-Bench author metadata") from error

    prompt = (upstream["instruction.md"].replace(b"under `/app`", b"in the workspace")
              .replace(b"/app/", b""))
    verifier = (upstream["tests/test_outputs.py"].replace(b'Path("/app")', b'Path(".")')
                .replace(b"/app/", b"").replace(b"under /app", b"in the workspace"))
    notice = (
        f"Terminal-Bench 2.0 / {manifest['original_id']}\n"
        f"Upstream task author(s): {authors}\n"
        f"Upstream source: {manifest['repository']}/tree/{manifest['revision']}/{upstream_path}\n"
        "Licensed under the Apache License, Version 2.0. See LICENSE.\n\n"
        f"{TERMINAL_ADAPTATION}\n"
        "Harness Lab runs the original pytest assertions in its data-only verifier. "
        "Reward is 1 when every upstream check passes and 0 otherwise. "
        "The original Dockerfile and task metadata are retained for provenance.\n"
    )
    grading = json.dumps({"mode": "data-only", "groups": ["f2p"]}, indent=2, sort_keys=True) + "\n"
    workspace = {f"workspace/{path.rsplit('/', 1)[-1]}": contents for path, contents in upstream.items()
                 if path.startswith("environment/") and path != "environment/Dockerfile"}
    return {
        "LICENSE": license_bytes,
        "NOTICE": notice.encode("utf-8"),
        "grading.json": grading.encode("utf-8"),
        "prompt.md": f"<!-- {TERMINAL_ADAPTATION} -->\n\n".encode("utf-8") + prompt,
        "upstream/Dockerfile": upstream["environment/Dockerfile"],
        "upstream/task.toml": upstream["task.toml"],
        "verifier/test_f2p.py": f"# {TERMINAL_ADAPTATION}\n".encode("utf-8") + verifier,
        **(workspace or {"workspace/.gitkeep": b""}),
    }


def materialize(entry, manifest, manifest_bytes, destination, fetch):
    """Write a task into an empty staging directory using a verified fetch callback."""
    upstream_path = _relative_path(manifest.get("upstream_path"))
    pins = _pins(manifest, "files")
    adapter = entry["adapter"]
    if adapter == "terminal-bench-2":
        if manifest.get("original_id") != entry["original_id"]:
            raise ValueError("Terminal-Bench task identity differs from its manifest")
        files = _terminal_files(manifest, upstream_path, fetch)
    elif adapter in {"plain", "mlops-contract"}:
        files = {path: fetch(path if adapter == "mlops-contract" and path == "LICENSE"
                             else f"{upstream_path}/{path}", digest) for path, digest in pins.items()}
    else:
        raise ValueError(f"Unknown task adapter: {adapter}")

    if adapter == "mlops-contract":
        files["grading.json"] = (json.dumps({"mode": entry["grader"]}) + "\n").encode("utf-8")
    if adapter in {"terminal-bench-2", "mlops-contract"}:
        files["provenance.json"] = manifest_bytes
    for path, contents in files.items():
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(contents)
