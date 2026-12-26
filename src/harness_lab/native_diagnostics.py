"""Retain native failure diagnostics outside the measured project."""

from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import shutil
import stat

from .evaluation import GROUPS
from .native_isolation import EVIDENCE_PATH, project_root


@contextmanager
def _directory(path, *, parent=None, private=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(path, flags, dir_fd=parent)
    try:
        if private:
            info = os.fstat(descriptor)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PermissionError("The evidence directory is not private")
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def _absolute_directory(path):
    """Open fixed paths without following symlinks in any component."""
    with ExitStack() as stack:
        parent = stack.enter_context(_directory(path.anchor))
        for component in path.parts[1:]:
            parent = stack.enter_context(_directory(component, parent=parent))
        yield parent


def _output(directory, name):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    return os.fdopen(os.open(name, flags, 0o600, dir_fd=directory), "wb")


def _copy(source, name, destination, target):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=source), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            return False
        with _output(destination, target) as output:
            shutil.copyfileobj(stream, output)
    return True


def _save_attempt(row, events, grading, destination, harness):
    saved = missing = False
    if error := row.get("error"):
        try:
            with _output(destination, "error.txt") as stream:
                stream.write((error + "\n").encode("utf-8", errors="backslashreplace"))
            saved = True
        except OSError:
            missing = True
    sources = (
        (events.parent, ((events.name, f"{harness}.jsonl"), (events.with_suffix(".stderr").name, f"{harness}.stderr"))),
        (grading, tuple((f"{group}.{ext}", f"{group}.{ext}") for group in (*GROUPS, "local")
                        for ext in ("log", "xml"))),
    )
    for path, files in sources:
        try:
            with _absolute_directory(path) as source:
                for filename, name in files:
                    try:
                        copied = _copy(source, filename, destination, name)
                        saved |= copied
                        missing |= not copied
                    except FileNotFoundError:
                        pass
                    except OSError:
                        missing = True
        except FileNotFoundError:
            pass
        except OSError:
            missing = True
    return saved, missing


def retain_evidence(run_id, failures, *, harness="codex"):
    """Publish only known diagnostic files, after the last trial has ended."""
    if not failures:
        return None, False
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        return None, True
    try:
        home = Path.home()
        root = home / EVIDENCE_PATH
        project = project_root(Path.cwd()) or Path.cwd()
        if not home.is_absolute() or ".." in home.parts or root.is_relative_to(project):
            return None, True
        with ExitStack() as stack:
            directory = stack.enter_context(_absolute_directory(home))
            for component in EVIDENCE_PATH.parts:
                try:
                    os.mkdir(component, 0o700, dir_fd=directory)
                except FileExistsError:
                    pass
                directory = stack.enter_context(_directory(component, parent=directory,
                                                           private=component in {"harness-lab", "evidence"}))
            os.mkdir(run_id, 0o700, dir_fd=directory)
            run = stack.enter_context(_directory(run_id, parent=directory, private=True))
            incomplete = retained = False
            for attempt, row, events, grading in failures:
                try:
                    os.mkdir(attempt, 0o700, dir_fd=run)
                    with _directory(attempt, parent=run, private=True) as destination:
                        saved, missing = _save_attempt(row, events, grading, destination, harness)
                    if saved:
                        retained = True
                        row["evidence"] = f"{run_id}/{attempt}"
                    incomplete |= missing or not saved
                except OSError:
                    incomplete = True
    except (OSError, RuntimeError):
        return None, True
    return (root if retained else None), incomplete
