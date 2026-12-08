"""Apply the same pinned, project-local setup in user projects and eval trials."""

from __future__ import annotations

import hashlib
import json
import ntpath
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import stat
import tempfile

from . import __version__

HARNESSES = ("codex", "claude-code", "opencode", "hermes")
STATE = ".harness-lab/setup.json"
BEGIN = b"<!-- harness-lab:begin -->"
END = b"<!-- harness-lab:end -->"


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def published_root() -> Path:
    source = Path(__file__).resolve().parents[2]
    if (source / "setups/manifest.json").is_file():
        return source
    bundled = Path(__file__).resolve().parent / "data/published"
    if (bundled / "setups/manifest.json").is_file():
        return bundled
    raise ValueError("Published setup assets are missing; reinstall harness-lab.")


def _reserved_windows_name(value: str) -> bool:
    # ntpath gained this in 3.13; pathlib removed its older method in 3.15.
    checker = getattr(ntpath, "isreserved", None)
    return checker(value) if checker else PureWindowsPath(value).is_reserved()


def _relative(value: str) -> Path:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ValueError(f"Expected a safe relative manifest path: {value!r}")
    destination = Path(*path.parts)
    if isinstance(destination, PureWindowsPath) and (
        destination.anchor or any(
            any(character in '<>:"|?*' or ord(character) < 32 for character in part)
            or part.endswith((" ", ".")) or _reserved_windows_name(part)
            for part in destination.parts
        )
    ):
        raise ValueError(f"Expected a safe relative manifest path: {value!r}")
    return destination


def _read_json(path: Path) -> dict:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError(f"Unsupported manifest or state schema: {path}")
    return value


def load_manifest(manifest_path: Path | None = None) -> dict:
    """Read the default manifest without modifying a project."""
    path = Path(manifest_path) if manifest_path else published_root() / "setups/manifest.json"
    manifest = _read_json(path)
    if set(manifest.get("harnesses", {})) != set(HARNESSES):
        raise ValueError("The published manifest must define every supported harness.")
    return manifest


def _checked_content(root: Path, entry: dict, key: str = "source") -> bytes:
    path = root / _relative(entry[key])
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Published asset escapes its bundle: {path}")
    content = path.read_bytes()
    if sha256(content) != entry["sha256"]:
        raise ValueError(f"Published asset hash mismatch: {path}")
    return content


def _linked_path(path: Path) -> bool:
    # Path.is_junction() starts in Python 3.12. lstat exposes Windows reparse
    # attributes in 3.11 too, including directory junctions and dangling links.
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (stat.S_ISLNK(info.st_mode) or
            bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def _checkout_text_variant(relative: str, current: bytes, desired: bytes, previous: set) -> bool:
    # Git autocrlf can rewrite these published text assets after installation.
    # Other file types and binary content still require an exact hash match.
    if PurePosixPath(relative).suffix.lower() not in {".md", ".toml"} or b"\0" in current:
        return False
    try:
        current.decode("utf-8")
    except UnicodeDecodeError:
        return False
    normalized = current.replace(b"\r\n", b"\n")
    return normalized == desired or sha256(normalized) in previous


def _safe_destination(project: Path, relative: str) -> Path:
    path = project / _relative(relative)
    for candidate in (path, *path.parents):
        if candidate == project:
            break
        if _linked_path(candidate):
            raise ValueError(f"Refusing a linked setup path: {candidate}")
        if candidate.exists() and candidate != path and not candidate.is_dir():
            raise ValueError(f"Setup parent is not a directory: {candidate}")
    if path.exists() and not path.is_file():
        raise ValueError(f"Setup destination is not a file: {path}")
    return path


def _hermes_context(project: Path, fallback: str) -> str:
    names = [".hermes.md", "HERMES.md", "AGENTS.override.md", "AGENTS.md", "agents.md", "CLAUDE.md", ".cursorrules"]
    for name in names:
        path = project / name
        if _linked_path(path) or (path.is_file() and path.read_bytes().strip()):
            return name
    if any((project / ".cursor/rules").glob("*.mdc")):
        return ".cursorrules"
    return fallback


def _guidance(harness: str, context: str | None = None) -> bytes:
    read = b"Read `.agent-setup/JUDGMENT.md` for engineering guidance."
    include = b"@.agent-setup/JUDGMENT.md"
    # Hermes also loads CLAUDE.md, but does not expand Claude's @ imports.
    if context == "CLAUDE.md":
        guidance = (include + b"\nWhen the import above is shown as literal text, read "
                    b"`.agent-setup/JUDGMENT.md` for engineering guidance.")
    else:
        guidance = include if harness == "claude-code" else read
    return (BEGIN + b"\n" + guidance + b"\nFor specialist routing, see `.agent-setup/ROUTING.md`. "
            b"For production ML changes, use `.agent-setup/production-ml-working-agreement.md`.\n" + END + b"\n")


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    descriptor, temporary = tempfile.mkstemp(prefix=".harness-lab-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def apply_setup(project: Path, harness: str, *, manifest_path: Path | None = None) -> dict:
    """Apply pinned assets, preserving existing edits and returning setup provenance.

    All conflicts are checked before writing. A prior installed file can be updated
    only while its bytes still match the recorded hash. No home configuration or
    credentials are read, copied, or written.
    """
    if harness not in HARNESSES:
        raise ValueError(f"Unknown harness: {harness}")
    project = Path(project).resolve(strict=True)
    if not project.is_dir():
        raise ValueError("Project must be an existing directory.")
    path = Path(manifest_path).resolve() if manifest_path else published_root() / "setups/manifest.json"
    root = path.parent.parent
    manifest = load_manifest(path)
    host_bytes = _checked_content(root, manifest["harnesses"][harness], "manifest")
    host = json.loads(host_bytes)
    if host.get("schema_version") != 1 or host.get("harness") != harness:
        raise ValueError("Harness manifest does not match the requested harness.")
    if host.get("requires_git_root") and not (project / ".git").exists():
        raise ValueError("Hermes project skills require the Git checkout root; pass it to --project.")

    state_path = _safe_destination(project, STATE)
    state = _read_json(state_path) if state_path.exists() else {"schema_version": 1, "harnesses": {}}
    previous_files = {}
    for installation in state.get("harnesses", {}).values():
        for target, digest in installation.get("files", {}).items():
            previous_files.setdefault(target, set()).add(digest)
    desired = {}
    for entry in [*manifest["shared_files"], *host["files"]]:
        target = entry["target"]
        if target == STATE or target in desired:
            raise ValueError(f"Duplicate or reserved setup destination: {target}")
        _safe_destination(project, target)
        desired[target] = _checked_content(root, entry)
    conflicts = []
    for target, content in desired.items():
        destination = project / target
        if destination.exists():
            current = destination.read_bytes()
            previous = previous_files.get(target, set())
            if (current != content and sha256(current) not in previous and
                    not _checkout_text_variant(target, current, content, previous)):
                conflicts.append(target)

    context = _hermes_context(project, host["instructions"]) if harness == "hermes" else host["instructions"]
    entry_path = _safe_destination(project, context)
    original = entry_path.read_bytes() if entry_path.exists() else b""
    block = _guidance(harness, context)
    if BEGIN in original or END in original:
        normalized = original.replace(b"\r\n", b"\n")
        updated = original
        if original.count(BEGIN) != 1 or original.count(END) != 1:
            conflicts.append(context + " (managed guidance differs)")
        elif block not in normalized:
            matched_installations = []
            if context == "CLAUDE.md":
                for prior in ("claude-code", "hermes"):
                    candidate = _guidance(prior)
                    if candidate not in normalized:
                        continue
                    digest = sha256(candidate)
                    matched_installations = [
                        item for item in state.get("harnesses", {}).values()
                        if item.get("instructions") == context and item.get("guidance_sha256") == digest
                    ]
                    if matched_installations:
                        break
            if not matched_installations:
                conflicts.append(context + " (managed guidance differs)")
            else:
                start = original.index(BEGIN)
                end = original.index(END) + len(END)
                newline = b"\r\n" if original[start:].startswith(BEGIN + b"\r\n") else b"\n"
                updated = original[:start] + block.removesuffix(b"\n").replace(b"\n", newline) + original[end:]
                for item in matched_installations:
                    item["guidance_sha256"] = sha256(block)
    else:
        separator = b"" if not original or original.endswith(b"\n\n") else (b"\n" if original.endswith(b"\n") else b"\n\n")
        updated = original + separator + block
    if conflicts:
        raise ValueError("Existing files differ; preserve or reconcile them before setup:\n" + "\n".join(conflicts))

    provenance = {
        "release": manifest["release"], "cli_version": __version__, "harness": harness,
        "manifest_sha256": sha256(path.read_bytes()), "harness_manifest_sha256": sha256(host_bytes),
        "instructions": context, "guidance_sha256": sha256(block),
        "skill_directory": host["skill_directory"],
        "files": {target: sha256(content) for target, content in sorted(desired.items())},
    }
    state["harnesses"][harness] = provenance
    desired[context] = updated
    desired[STATE] = (json.dumps(state, indent=2, sort_keys=True) + "\n").encode()
    for target, content in desired.items():
        destination = project / target
        if not destination.exists() or destination.read_bytes() != content:
            _atomic_write(destination, content)
    return provenance
