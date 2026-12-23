"""Acquire pinned benchmark inputs without running any benchmark code."""
from __future__ import annotations

import errno
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, build_opener


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(url: str) -> bytes:
    deadline = time.monotonic() + 20
    limit = 64 * 1024 * 1024
    data = bytearray()
    with build_opener(NoRedirects()).open(url, timeout=20) as response:
        while chunk := response.read1(64 * 1024):
            data.extend(chunk)
            if len(data) > limit:
                raise ValueError(f"Upstream file exceeds the download size limit: {url}")
            if time.monotonic() > deadline:
                raise TimeoutError(f"Timed out downloading {url}")
    return bytes(data)


def cache_root() -> Path:
    override = os.environ.get("HARNESS_LAB_CACHE")
    if override is not None:
        root = Path(override)
        if not root.is_absolute() or ".." in root.parts:
            raise ValueError("HARNESS_LAB_CACHE must be an absolute path without parent traversal")
        return root
    xdg = Path(os.environ.get("XDG_CACHE_HOME", ""))
    return (xdg if xdg.is_absolute() and ".." not in xdg.parts else Path.home() / ".cache") / "harness-lab"


def raw_prefix(entry):
    repo = re.fullmatch(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9_.-]*)",
                       entry["source"])
    revision = entry["revision"]
    if repo is None or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Source must identify a GitHub repository and a full commit SHA")
    return f"https://raw.githubusercontent.com/{repo[1]}/{revision}/"


def verified_fetch(prefix, relative_path, sha256):
    if (not isinstance(relative_path, str) or any(part in {"", ".", ".."} for part in relative_path.split("/"))
            or any(ord(char) < 32 or ord(char) == 127 or char in "\\:" for char in relative_path)):
        raise ValueError(f"Unsafe upstream file path {relative_path!r}")
    if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ValueError(f"Invalid source SHA-256 for {relative_path}")
    try:
        data = download(prefix + quote(relative_path, safe="/"))
    except (OSError, HTTPException) as error:
        raise ValueError(f"Download failed for {relative_path}: {error}. Retry with access to raw.githubusercontent.com") from error
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"Upstream SHA-256 mismatch for {relative_path}")
    return data


def acquire(entry, data: Path, verify_task_pin) -> Path:
    """Return a verified cache entry, publishing a complete tree atomically on a miss."""
    task, digest = entry["id"], entry["sha256"]
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", task) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError(f"Invalid task cache identity: {task!r}")
    root = cache_root()
    cached = root / f"{task}-{digest}"

    from .adapters import materialize

    manifest_path = data / "index" / "sources" / f"{task}.json"
    try:
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise ValueError(f"Missing or unsafe source manifest: {manifest_path}")
        manifest_bytes = manifest_path.read_bytes()
        manifest = json.loads(manifest_bytes)
        if (not isinstance(manifest, dict) or manifest.get("repository") != entry["source"]
                or manifest.get("revision") != entry["revision"]):
            raise ValueError("Source manifest repository or revision differs from the release index")
    except (OSError, ValueError) as error:
        raise ValueError(f"Invalid source manifest for task {task}: {error}") from error

    def verify_cached():
        try:
            verify_task_pin(cached, entry)
        except (OSError, ValueError) as error:
            raise ValueError(f"Invalid cached task {task}: {error}. Remove {cached} and fetch it again") from error
        return cached

    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError(f"Cache root for {task} must be a directory: {root}")
    if cached.exists() or cached.is_symlink():
        return verify_cached()
    if os.environ.get("HARNESS_LAB_OFFLINE") == "1":
        raise ValueError(f"Task {task} is unavailable offline in {root}. Fetch it with HARNESS_LAB_OFFLINE unset")

    try:
        prefix = raw_prefix(entry)

        def fetch(relative_path, sha256):
            return verified_fetch(prefix, relative_path, sha256)

        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink():
            raise ValueError(f"Cache root is a link: {root}")
        with tempfile.TemporaryDirectory(prefix=f".{task}-", dir=root) as staging:
            destination = Path(staging) / "task"
            destination.mkdir()
            materialize(entry, manifest, manifest_bytes, destination, fetch)
            verify_task_pin(destination, entry)
            try:
                destination.rename(cached)
            except OSError as error:
                # Another process can publish the same nonempty directory first.
                if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                    raise
                return verify_cached()
    except (OSError, ValueError) as error:
        raise ValueError(f"Could not acquire task {task}: {error}") from error
    return cached
