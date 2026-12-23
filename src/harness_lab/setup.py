"""Apply and remove pinned, project-local harness setup."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
import hashlib
from importlib import metadata
import json
import ntpath
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import tempfile
from typing import NamedTuple

from . import __version__
from .setup_layout import GUIDE_NAMES, HARNESSES, PROJECT_LAYOUT, guide_directory

_ROLE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_DEFAULT_BUILD = Path("builds/staff-engineer")

# Canonical target/hash maps from the v0.2.0 setup, the first per-harness receipt format.
_PUBLISHED_FILE_MAPS = {
    "codex": {"c50fe97601de0faea2992422dcf87c694951446e5284e944c0f053f8ae25f71d"},
    "claude-code": {"f03d7370ee090b2305c3c765d86c2290e17db51b9eadeccd8a171a73fee81189"},
    "opencode": {"6bf613e6901dec6e42e16ae2eab168c525089b9c7ab7d2cfa7d3b5ddf4e3a0ca"},
    "hermes": {"193670689b8700006253affa00144620efde74633b973730c8a338f23982925c"},
}


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _installed_source_commit() -> str | None:
    try:
        direct_url = metadata.distribution("harness-lab").read_text("direct_url.json")
        source = json.loads(direct_url) if direct_url is not None else None
    except (metadata.PackageNotFoundError, OSError, ValueError):
        return None
    url = source.get("url") if isinstance(source, dict) else None
    if isinstance(url, str):
        match = re.fullmatch(r"https://github\.com/tseste/harness-lab/archive/([0-9a-f]{40})\.tar\.gz", url)
        if match:
            return match.group(1)
    return None


def _file_map_digest(pins: dict[str, str]) -> str:
    return sha256(json.dumps(pins, sort_keys=True, separators=(",", ":")).encode())


def published_root() -> Path:
    package = Path(__file__).resolve().parent
    source = package.parents[1] / _DEFAULT_BUILD
    if (source / "manifest.json").is_file():
        return source
    bundled = package / "data" / _DEFAULT_BUILD
    if (bundled / "manifest.json").is_file():
        return bundled
    raise ValueError("Bundled staff-engineer build is missing. Reinstall harness-lab.")


def resolve_build(path: Path) -> Path:
    """Resolve an explicitly selected build directory."""
    if path == _DEFAULT_BUILD and not path.exists() and not _linked_path(path):
        return published_root()
    manifest = path / "manifest.json"
    if not path.is_dir() or not manifest.is_file() or _linked_path(manifest):
        raise ValueError(f"Expected a build directory with a regular manifest.json: {path}")
    return path.resolve(strict=True)


def _reserved_windows_name(value: str) -> bool:
    # ntpath gained this in 3.13; pathlib removed its older method in 3.15.
    checker = getattr(ntpath, "isreserved", None)
    return checker(value) if checker else PureWindowsPath(value).is_reserved()


def _relative(value: str) -> Path:
    if not isinstance(value, str):
        raise ValueError(f"Expected a safe relative manifest path: {value!r}")
    path = PurePosixPath(value)
    if (not path.parts or path.as_posix() != value or path.is_absolute()
            or ".." in path.parts or "\\" in value or "\0" in value):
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


def _decode_json(content: bytes, path: Path) -> dict:
    value = json.loads(content)
    if (not isinstance(value, dict) or type(value.get("schema_version")) is not int
            or value["schema_version"] != 1):
        raise ValueError(f"Unsupported manifest or state schema: {path}")
    return value


def _read_json(path: Path) -> dict:
    return _decode_json(path.read_bytes(), path)


def load_manifest(manifest_path: Path | None = None) -> dict:
    """Read the default manifest without modifying a project."""
    path = Path(manifest_path) if manifest_path else published_root() / "manifest.json"
    return _manifest(path.read_bytes(), path)


def _manifest(content: bytes, path: Path) -> dict:
    manifest = _decode_json(content, path)
    release = manifest.get("release")
    if not isinstance(release, str) or not release.strip() or not release.isprintable():
        raise ValueError(f"Expected a nonempty release label in the build manifest: {path}")
    harnesses = manifest.get("harnesses")
    if not isinstance(harnesses, dict) or set(harnesses) != set(HARNESSES):
        raise ValueError("The published manifest must define every supported harness.")
    return manifest


def _checked_content(root: Path, entry: dict, key: str = "source") -> bytes:
    if not isinstance(entry, dict):
        raise ValueError(f"Invalid published asset in {root}")
    path = root / _relative(entry[key])
    if _linked_path(path) or not path.resolve().is_relative_to(root.resolve()):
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


def _checkout_text_variant(relative: str, current: bytes, desired: bytes | None, previous: set[str]) -> bool:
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
    parts = _relative(relative).parts
    path = project
    for part in parts[:-1]:
        path = path / part
        if _linked_path(path):
            raise ValueError(f"Refusing a linked setup path: {path}")
        if path.exists() and not path.is_dir():
            raise ValueError(f"Setup parent is not a directory: {path}")
    path = path / parts[-1]
    if _linked_path(path):
        raise ValueError(f"Refusing a linked setup path: {path}")
    if path.exists() and not path.is_file():
        raise ValueError(f"Setup destination is not a file: {path}")
    return path


def _read_optional(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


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


def _project_root(project: Path, harness: str) -> Path:
    if harness not in HARNESSES:
        raise ValueError(f"Unknown harness: {harness}")
    project = Path(project).resolve(strict=True)
    if not project.is_dir():
        raise ValueError("Project must be an existing directory.")
    return project


def setup_receipt(harness: str) -> str:
    return f"{guide_directory(harness)}/setup.json"


def _allowed_target(target: str, harness: str, scope: str, guide_dir: str) -> bool:
    _relative(target)
    path = PurePosixPath(target)
    if path.parent.as_posix() == guide_dir:
        return path.name in GUIDE_NAMES
    if harness == "hermes":
        return (path.name == "SKILL.md" and path.parent.parent.as_posix() == f"{scope}/skills"
                and _ROLE.fullmatch(path.parent.name) is not None)
    suffix = ".toml" if harness == "codex" else ".md"
    return (path.parent.as_posix() == f"{scope}/agents" and path.suffix == suffix
            and _ROLE.fullmatch(path.stem) is not None)


def _publication(harness: str, manifest_path: Path | None) -> tuple[Path, dict, dict, dict, str, str]:
    path = Path(manifest_path) if manifest_path else published_root() / "manifest.json"
    root = path.parent.resolve(strict=True)
    path = root / path.name
    if not path.is_file() or _linked_path(path):
        raise ValueError(f"Expected a regular build manifest: {path}")
    manifest_bytes = path.read_bytes()
    manifest = _manifest(manifest_bytes, path)
    entry = manifest["harnesses"][harness]
    host_bytes = _checked_content(root, entry, "manifest")
    host = _decode_json(host_bytes, root / entry["manifest"])
    scope, instructions, skill_directory = PROJECT_LAYOUT[harness]
    guide_dir = guide_directory(harness)
    if (host.get("harness") != harness or host.get("instructions") != instructions
            or host.get("setup_directory") != guide_dir or host.get("skill_directory") != skill_directory):
        raise ValueError("Harness manifest does not match the requested project layout.")
    if not isinstance(host.get("files"), list):
        raise ValueError("Harness manifest must list its published files.")
    targets = {}
    for asset in host["files"]:
        if not isinstance(asset, dict):
            raise ValueError("Invalid asset in the harness manifest.")
        target = asset["target"]
        if not _allowed_target(target, harness, scope, guide_dir) or target in targets:
            raise ValueError(f"Duplicate or invalid setup destination: {target}")
        digest = asset.get("sha256")
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise ValueError(f"Invalid published asset hash for {target}")
        targets[target] = asset
    required = {f"{guide_dir}/{name}" for name in GUIDE_NAMES}
    if harness == "hermes":
        required.add(instructions)
    if not required <= targets.keys():
        raise ValueError("Harness manifest is missing published project guidance.")
    return root, manifest, host, targets, sha256(manifest_bytes), sha256(host_bytes)


def _receipt(content: bytes, path: Path, host: dict, pins: dict[str, str]) -> dict:
    record = _decode_json(content, path)
    if any(record.get(key) != host[key] for key in ("harness", "instructions", "skill_directory")):
        raise ValueError(f"Setup receipt does not match the requested harness: {path}")
    files = record.get("files")
    if files != pins and (not isinstance(files, dict) or
                          _file_map_digest(files) not in _PUBLISHED_FILE_MAPS[host["harness"]]):
        raise ValueError(f"Setup receipt does not match the published file paths and hashes: {path}\n"
                         f"Use the matching published release ({record.get('release')!r}) to uninstall "
                         "this setup before installing a different release.")
    owned = record.get("owned_files")
    if (not isinstance(owned, list) or any(not isinstance(name, str) or name not in files for name in owned)
            or len(owned) != len(set(owned))):
        raise ValueError(f"Setup receipt contains invalid ownership claims: {path}")
    return record


def _matches_pin(target: str, current: bytes, digest: str) -> bool:
    return sha256(current) == digest or _checkout_text_variant(target, current, None, {digest})


@contextmanager
def _setup_lock(project: Path, receipt: str):
    lock = _safe_destination(project, str(PurePosixPath(receipt).with_suffix(".lock")))
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError(f"Setup is locked at {lock}. If no setup command is running, remove the lock and retry.") from None
    try:
        os.close(descriptor)
        yield
    finally:
        lock.unlink()


def _change(path: Path, content: bytes | None) -> None:
    if content is None:
        path.unlink()
    else:
        _atomic_write(path, content)


def _commit(project: Path, receipt: str, observed: dict[str, bytes | None],
            changes: dict[str, bytes | None], *, restore_on_error: bool = False,
            already_locked: bool = False) -> None:
    if not changes:
        return
    with nullcontext() if already_locked else _setup_lock(project, receipt):
        for name, previous in observed.items():
            if _read_optional(_safe_destination(project, name)) != previous:
                raise ValueError(f"Setup changed during the operation. Retry after checking {name}.")
        attempted = []
        try:
            for name, content in changes.items():
                path = _safe_destination(project, name)
                if _read_optional(path) != observed[name]:
                    raise ValueError(f"Setup changed during the operation. Retry after checking {name}.")
                attempted.append(name)
                _change(path, content)
        except (OSError, ValueError, KeyboardInterrupt) as error:
            if restore_on_error:
                failed = []
                restore_order = [name for name in reversed(attempted) if name != receipt]
                if receipt in attempted:
                    restore_order.append(receipt)
                for name in restore_order:
                    # If a changed file could not be restored, retain its ownership receipt.
                    if name == receipt and failed:
                        break
                    try:
                        path = _safe_destination(project, name)
                        current = _read_optional(path)
                        if current == observed[name]:
                            continue
                        if current == changes[name]:
                            _change(path, observed[name])
                        else:
                            failed.append(name)
                    except (OSError, ValueError):
                        failed.append(name)
                if failed:
                    paths = ", ".join(failed)
                    raise OSError(f"{error}\nCould not restore files after interrupted setup: {paths}") from error
            raise


def apply_setup(project: Path, harness: str, *, manifest_path: Path | None = None) -> dict:
    """Install pinned assets and return the persisted harness receipt."""
    project = _project_root(project, harness)
    record, observed, changes = _plan_setup(project, harness, manifest_path)
    _commit(project, setup_receipt(harness), observed, changes, restore_on_error=True)
    return record


def _plan_setup(project: Path, harness: str, manifest_path: Path | None, *, clean: bool = False):
    from .setup_guidance import install_guidance
    from .setup_legacy import has_legacy_setup

    root, manifest, host, targets, manifest_hash, host_hash = _publication(harness, manifest_path)
    if host.get("requires_git_root") and not (project / ".git").exists():
        raise ValueError("Hermes project skills require the Git checkout root. Pass it to --project.")

    relative = setup_receipt(harness)
    def observe(name):
        destination = _safe_destination(project, name)
        return None if clean else _read_optional(destination)

    state = observe(relative)
    hashes = {name: asset["sha256"] for name, asset in targets.items()}
    previous = _receipt(state, project / relative, host, hashes) if state is not None else None
    if not clean and previous is None and has_legacy_setup(project, harness):
        raise ValueError(_legacy_message(harness) + " Then run apply again.")
    old_hashes = previous["files"] if previous else {}
    owned = set(previous["owned_files"]) if previous else set()
    observed = {relative: state}
    changes = {}
    conflicts = []
    for target, asset in sorted(targets.items()):
        content = _checked_content(root, asset)
        current = observe(target)
        observed[target] = current
        if current is None:
            owned.add(target)
            changes[target] = content
        elif current != content:
            matches_new = _checkout_text_variant(target, current, content, set())
            if target in owned and (matches_new or _matches_pin(target, current, old_hashes[target])):
                changes[target] = content
            elif not matches_new:
                conflicts.append(target)
    if conflicts:
        raise ValueError("Existing files differ. Preserve or reconcile them before applying the build:\n"
                         + "\n".join(conflicts))
    for target in sorted(owned - hashes.keys()):
        current = observe(target)
        observed[target] = current
        if current is not None and _matches_pin(target, current, old_hashes[target]):
            changes[target] = None
        owned.remove(target)

    instructions = host["instructions"]
    if instructions in hashes:
        metadata = {"guidance_sha256": hashes[instructions]}
    else:
        current = observe(instructions)
        observed[instructions] = current
        guidance, metadata = install_guidance(harness, current, host["setup_directory"], previous)
        if guidance != current:
            changes[instructions] = guidance
    record = {
        "schema_version": 1,
        "release": manifest["release"],
        "cli_version": __version__,
        "harness": harness,
        "manifest_sha256": manifest_hash,
        "harness_manifest_sha256": host_hash,
        "instructions": instructions,
        "skill_directory": host["skill_directory"],
        "files": hashes,
        "owned_files": sorted(owned),
        **metadata,
    }
    if source_commit := _installed_source_commit():
        record["source_commit"] = source_commit
    encoded = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode()
    if encoded != state:
        if previous is not None and old_hashes != hashes:
            # Keep the prior pins until the associated assets have been replaced.
            changes[relative] = encoded
        else:
            # Record ownership before writing assets so an interrupted install can resume.
            changes = {relative: encoded, **changes}
    return record, observed, changes


def _legacy_message(harness: str) -> str:
    return f"Legacy {harness} setup found. Run harness-lab uninstall {harness} --legacy --project PATH."


class UninstallResult(NamedTuple):
    found: bool
    kept: list[str]
    unresolved_guidance: str | None = None


def uninstall_setup(project: Path, harness: str, *, legacy: bool = False,
                    manifest_path: Path | None = None) -> UninstallResult:
    """Remove unchanged owned files and report retained edits."""
    project = _project_root(project, harness)
    if legacy:
        from .setup_legacy import LEGACY_STATE, uninstall_legacy

        if not _safe_destination(project, LEGACY_STATE).exists():
            return UninstallResult(False, [])
        with _setup_lock(project, LEGACY_STATE):
            return UninstallResult(*uninstall_legacy(project, harness))

    from .setup_guidance import uninstall_guidance
    from .setup_legacy import has_legacy_setup

    relative = setup_receipt(harness)
    state_path = _safe_destination(project, relative)
    state = _read_optional(state_path)
    if state is None:
        if has_legacy_setup(project, harness):
            raise ValueError(_legacy_message(harness))
        return UninstallResult(False, [])
    _, _, host, targets, _, _ = _publication(harness, manifest_path)
    pins = {name: asset["sha256"] for name, asset in targets.items()}
    record = _receipt(state, state_path, host, pins)
    owned = set(record["owned_files"])
    observed = {relative: state}
    changes = {}
    kept = []
    for target, digest in sorted(record["files"].items()):
        current = _read_optional(_safe_destination(project, target))
        observed[target] = current
        if current is None:
            continue
        if _matches_pin(target, current, digest):
            if target in owned:
                changes[target] = None
        else:
            kept.append(target)

    instructions = host["instructions"]
    if instructions not in record["files"]:
        current = _read_optional(_safe_destination(project, instructions))
        observed[instructions] = current
        guidance, retained = uninstall_guidance(harness, current, record)
        if retained:
            kept.append(instructions)
        elif guidance != current:
            changes[instructions] = guidance
    unresolved = instructions if instructions in kept else None
    if unresolved:
        # Retain guidance dependencies and the receipt until removal can finish.
        for name in GUIDE_NAMES:
            changes.pop(f"{host['setup_directory']}/{name}", None)
    else:
        # Detach native guidance before deleting its guides and remove the receipt last.
        if instructions in changes:
            guidance = changes.pop(instructions)
            changes = {instructions: guidance, **changes}
        changes[relative] = None
    _commit(project, relative, observed, changes)
    return UninstallResult(True, sorted(kept), unresolved)
