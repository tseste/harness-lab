"""Back up recognized project setup before replacing it with a fresh build."""

import os
from pathlib import Path
import shutil
import stat
import tempfile

from .setup import (
    _commit,
    _legacy_message,
    _linked_path,
    _plan_setup,
    _project_root,
    _safe_destination,
    _setup_lock,
    setup_receipt,
)
from .setup_layout import GUIDE_NAMES, PROJECT_LAYOUT, guide_directory
from .setup_legacy import has_legacy_setup

_HOST_FILES = {
    "codex": (".codex/config.toml", ".codex/hooks.json"),
    "claude-code": ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md",
                    ".claude/settings.json", ".claude/settings.local.json"),
    "opencode": ("opencode.json", "opencode.jsonc", ".opencode/opencode.json", ".opencode/opencode.jsonc"),
    "hermes": ("HERMES.md", ".hermes.md", ".hermes/config.yaml", ".hermes/config.yml",
               ".hermes/hooks.yaml", ".hermes/hooks.yml"),
}
_HOST_DIRECTORIES = {
    "codex": ("agents", "hooks", "rules", "skills"),
    "claude-code": ("agents", "commands", "hooks", "rules", "skills"),
    "opencode": ("agent", "agents", "command", "commands", "hooks", "mode", "modes",
                 "plugin", "plugins", "rules", "skill", "skills", "tool", "tools"),
    "hermes": ("agents", "hooks", "rules", "skills"),
}


def _checked_directory(path: Path) -> Path:
    for component in (*reversed(path.parents), path):
        if _linked_path(component) or (component.exists() and not component.is_dir()):
            raise ValueError(f"Expected a regular directory: {component}")
    return path


def _unlinked_regular_file(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def _backup_entries(path: Path):
    if _linked_path(path):
        raise ValueError(f"Refusing a linked setup path: {path}")
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode):
        yield path, info
        for child in sorted(path.iterdir()):
            yield from _backup_entries(child)
    elif _unlinked_regular_file(info):
        yield path, info
    else:
        raise ValueError(f"Expected a regular, unlinked setup file: {path}")


def _reset_paths(project: Path, harness: str, shared: bool) -> list[Path]:
    scope = PROJECT_LAYOUT[harness][0]
    files = [*_HOST_FILES[harness], setup_receipt(harness)]
    files.extend(f"{guide_directory(harness)}/{name}" for name in GUIDE_NAMES)
    directories = [f"{scope}/{name}" for name in _HOST_DIRECTORIES[harness]]
    if shared:
        files.extend(("AGENTS.md", "AGENTS.override.md"))
        directories.append(".agents/skills")
    paths = [_safe_destination(project, name) for name in files]
    paths.extend(_checked_directory(project / name) for name in directories)
    return [path for path in paths if path.exists()]


def _file_metadata(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            getattr(info, "st_file_attributes", 0))


def _backup_file(path: Path, destination: Path, observed: os.stat_result) -> None:
    # Verify the opened file before copying, even if a path changed during discovery.
    binary = getattr(os, "O_BINARY", 0)
    flags = os.O_RDONLY | binary | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        opened = os.fstat(source.fileno())
        path_metadata = _file_metadata(observed)
        opened_metadata = _file_metadata(opened)
        # Windows can report different modes and timestamps for a path and its handle.
        if (not _unlinked_regular_file(observed) or not _unlinked_regular_file(opened)
                or not opened.st_ino or not os.path.samestat(observed, opened)
                or _file_metadata(path.lstat()) != path_metadata):
            raise ValueError(f"Setup changed during the operation: {path}")
        mode = 0o600 | (observed.st_mode & stat.S_IXUSR)
        descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY | binary, mode)
        with os.fdopen(descriptor, "wb") as target:
            shutil.copyfileobj(source, target)
            if os.name == "posix":
                os.fchmod(target.fileno(), mode)
        if (_file_metadata(path.lstat()) != path_metadata
                or _file_metadata(os.fstat(source.fileno())) != opened_metadata):
            raise ValueError(f"Setup changed during the operation: {path}")


def _backup_root(project: Path) -> Path:
    state = Path(os.environ["XDG_STATE_HOME"]) if os.environ.get("XDG_STATE_HOME") else Path.home() / ".local/state"
    if not state.is_absolute():
        raise ValueError(f"Expected an absolute state directory: {state}")
    root = Path(os.path.abspath(state / "harness-lab"))
    if root.is_relative_to(project):
        raise ValueError(f"Clean backup must be outside the project: {root}")
    _checked_directory(root).mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and root.stat().st_mode & 0o022:
        raise ValueError(f"Clean backup directory is writable by other users: {root}")
    return root


def _create_backup(project: Path, root: Path, moved: list[tuple[Path, Path]]) -> Path:
    backup = Path(tempfile.mkdtemp(prefix="clean-", dir=root))
    try:
        for path, original in moved:
            for entry, info in _backup_entries(original):
                destination = backup / path.relative_to(project) / entry.relative_to(original)
                if stat.S_ISDIR(info.st_mode):
                    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    _backup_file(entry, destination, info)
    except BaseException:
        shutil.rmtree(backup)
        raise
    return backup


def _missing_parents(project: Path, paths) -> list[Path]:
    return sorted({parent for path in paths for parent in path.parents
                   if parent.is_relative_to(project) and not parent.exists()},
                  key=lambda parent: len(parent.parts), reverse=True)


def _prune(directories: list[Path]) -> None:
    for directory in directories:
        if directory.is_dir() and not _linked_path(directory) and not any(directory.iterdir()):
            directory.rmdir()


def _apply_locked(project: Path, receipt: str, observed: dict, changes: dict,
                  paths: list[Path], backup_root: Path | None) -> Path | None:
    # Keep originals on the project filesystem for rollback, including permissions.
    staging = None
    backup = None
    moved = []
    created = []
    try:
        if paths:
            staging = Path(tempfile.mkdtemp(prefix=".harness-lab-clean-", dir=project))
        for path in paths:
            original = staging / path.relative_to(project)
            original.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            moved.append((path, original))
            path.rename(original)
        if backup_root is not None:
            backup = _create_backup(project, backup_root, moved)
        created = _missing_parents(project, (project / name for name in changes))
        _commit(project, receipt, observed, changes, restore_on_error=True, already_locked=True)
    except BaseException as error:
        failures = []
        try:
            _prune(created)
        except OSError as restore_error:
            failures.append(str(restore_error))
        for path, original in reversed(moved):
            try:
                if original.exists() or _linked_path(original):
                    if path.exists() or _linked_path(path):
                        raise ValueError(f"Cannot replace a path created during clean apply: {path}")
                    original.rename(path)
            except (OSError, ValueError) as restore_error:
                failures.append(str(restore_error))
        if failures:
            raise OSError(f"{error}\nCould not fully restore setup: {', '.join(failures)}. "
                          f"Originals staged at {staging}. Backup at {backup}.") from error
        if staging is not None:
            shutil.rmtree(staging)
        if backup is not None:
            shutil.rmtree(backup)
        raise
    if staging is not None:
        try:
            shutil.rmtree(staging)
        except OSError as error:
            raise OSError(f"Installed the build, but could not remove staged setup at {staging}. "
                          f"Backup at {backup}. {error}") from error
    return backup


def apply_clean(project: Path, harness: str, *, manifest_path: Path, shared: bool = False) -> tuple[dict, Path | None]:
    """Install a build over the selected project setup, retaining a private backup."""
    project = _project_root(project, harness)
    record, observed, changes = _plan_setup(project, harness, manifest_path, clean=True)
    receipt = setup_receipt(harness)
    if has_legacy_setup(project, harness):
        raise ValueError(_legacy_message(harness))
    created = _missing_parents(project, (project / receipt,))
    try:
        with _setup_lock(project, receipt):
            paths = _reset_paths(project, harness, shared)
            for path in paths:
                for _ in _backup_entries(path):
                    pass
            backup_root = _backup_root(project) if paths else None
            backup = _apply_locked(project, receipt, observed, changes, paths, backup_root)
    except BaseException:
        _prune(created)
        raise
    return record, backup
