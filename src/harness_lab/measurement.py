"""Measure final workspace changes and summarize assigned attempts."""

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from math import isfinite
import os
from pathlib import Path
import stat
from statistics import median


METRICS = (
    ("files_touched", "files touched (final diff)"),
    ("lines_added", "lines added"),
    ("lines_deleted", "lines deleted"),
    ("binary_files", "binary files changed"),
    ("agent_seconds", "agent time (s)"),
    ("setup_seconds", "setup time (s)"),
    ("grading_seconds", "grading time (s)"),
    ("tokens", "total tokens"),
    ("input_tokens", "input tokens"),
    ("output_tokens", "output tokens"),
    ("cached_input_tokens", "cached input tokens"),
    ("tool_calls", "tool calls"),
    ("agent_turns", "agent turns"),
    ("cost_usd", "cost (USD)"),
    ("trial_seconds", "end-to-end time (s)"),
)
_DIFF_KEYS = tuple(key for key, _ in METRICS[:4])
_SCORED = {"passed", "failed", "timeout"}
_MAX_ENTRIES = 20_000
_MAX_DEPTH = 64
_MAX_FILE_BYTES = 4 * 1024 * 1024
_MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
_MAX_DIFF_WORK = 8_000_000
_MAX_DIFF_LINES = 250_000
_OPEN_FLAGS = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
               | getattr(os, "O_BINARY", 0))
_DIRECTORY_FLAG = getattr(os, "O_DIRECTORY", 0)
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)


@dataclass
class _Snapshot:
    # Transient workspace data is used only to calculate aggregate counts.
    files: dict = field(default_factory=dict, repr=False)
    complete: bool = True
    entries: int = 0
    size: int = 0


def _is_reparse_point(info):
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not _is_reparse_point(info)


def _identity_of(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _read_file(path, directory_fd, info, limit):
    if not _regular(info) or info.st_size > limit:
        raise OSError("Workspace file is unsafe or exceeds the measurement limit")
    fd = os.open(path, _OPEN_FLAGS, dir_fd=directory_fd)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not _regular(opened) or _identity_of(opened) != _identity_of(info):
            raise OSError("Workspace file changed before measurement")
        if directory_fd is None:
            current = os.stat(path, follow_symlinks=False)
            if not _regular(current) or _identity_of(current) != _identity_of(info):
                raise OSError("Workspace file changed before measurement")
        content = stream.read(limit + 1)
        finished = os.fstat(stream.fileno())
    if (len(content) > limit or len(content) != finished.st_size or not _regular(finished)
            or _identity_of(opened) != _identity_of(finished)):
        raise OSError("Workspace file changed or exceeded the measurement limit")
    return stat.S_IMODE(finished.st_mode), content


def _scan(directory, parent, result, *, expected=None):
    directory_fd = directory if isinstance(directory, int) else None
    before = os.fstat(directory_fd) if directory_fd is not None else directory.lstat()
    if (not stat.S_ISDIR(before.st_mode) or _is_reparse_point(before)
            or (expected is not None and _identity_of(before) != _identity_of(expected))):
        raise OSError("Workspace directory is unsafe or changed during measurement")
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name == ".git":
                continue
            result.entries += 1
            if result.entries > _MAX_ENTRIES or len(parent) >= _MAX_DEPTH:
                raise OSError("Workspace exceeds the measurement entry or depth limit")
            name = (*parent, entry.name)
            path = entry.name if directory_fd is not None else directory / entry.name
            if directory_fd is None:
                current = directory.lstat()
                if _is_reparse_point(current) or _identity_of(before) != _identity_of(current):
                    raise OSError("Workspace directory changed during measurement")
            info = os.stat(path, dir_fd=directory_fd, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode) and not _is_reparse_point(info):
                if directory_fd is None:
                    _scan(path, name, result, expected=info)
                else:
                    child = os.open(path, _OPEN_FLAGS | _DIRECTORY_FLAG, dir_fd=directory_fd)
                    try:
                        _scan(child, name, result, expected=info)
                    finally:
                        os.close(child)
            else:
                limit = min(_MAX_FILE_BYTES, _MAX_SNAPSHOT_BYTES - result.size)
                mode, content = _read_file(path, directory_fd, info, limit)
                result.files[name] = (mode, content)
                result.size += len(content)
    after = os.fstat(directory_fd) if directory_fd is not None else directory.lstat()
    if _is_reparse_point(after) or _identity_of(before) != _identity_of(after):
        raise OSError("Workspace directory changed during measurement")


def snapshot(root):
    """Capture a bounded, in-memory view of the prepared workspace."""
    result = _Snapshot()
    try:
        if (_DIRECTORY_FLAG and hasattr(os, "O_NOFOLLOW") and os.open in os.supports_dir_fd
                and os.stat in os.supports_dir_fd and os.scandir in os.supports_fd):
            directory = os.open(root, _OPEN_FLAGS | _DIRECTORY_FLAG)
            try:
                _scan(directory, (), result)
            finally:
                os.close(directory)
        else:
            _scan(Path(root), (), result)
    except OSError:
        result.complete = False
    if not result.complete:
        result.files.clear()
    return result


def _is_binary(content):
    if b"\0" in content:
        return True
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _lines(content):
    # Preserve the final newline as part of the last line, as a file diff does.
    lines = content.split(b"\n")
    return [line + b"\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])


def _line_count(content):
    return content.count(b"\n") + bool(content and not content.endswith(b"\n"))


def _line_delta(old, new, work):
    if not old or not new:
        return _line_count(new), _line_count(old), work
    if _line_count(old) + _line_count(new) > _MAX_DIFF_LINES:
        return None, None, -1
    old, new = _lines(old), _lines(new)
    start, old_end, new_end = 0, len(old), len(new)
    while start < min(old_end, new_end) and old[start] == new[start]:
        start += 1
    while start < min(old_end, new_end) and old[old_end - 1] == new[new_end - 1]:
        old_end -= 1
        new_end -= 1
    if start == min(old_end, new_end):
        return new_end - start, old_end - start, work
    work -= (old_end - start) * (new_end - start)
    if work < 0:
        return None, None, work
    matches = SequenceMatcher(None, old[start:old_end], new[start:new_end], autojunk=False)
    retained = sum(block.size for block in matches.get_matching_blocks())
    return new_end - start - retained, old_end - start - retained, work


def final_diff(before, root):
    """Return final-diff counts, with no paths or file contents in the result."""
    counts = dict.fromkeys(_DIFF_KEYS)
    if before is None or not before.complete:
        return counts
    after = snapshot(root)
    if not after.complete:
        return counts
    counts = dict.fromkeys(_DIFF_KEYS, 0)
    work = _MAX_DIFF_WORK
    for name in before.files.keys() | after.files.keys():
        previous, current = before.files.get(name), after.files.get(name)
        if previous == current:
            continue
        counts["files_touched"] += 1
        old = previous[1] if previous else b""
        new = current[1] if current else b""
        if _is_binary(old) or _is_binary(new):
            counts["binary_files"] += 1
        elif old != new and work >= 0:
            added, deleted, work = _line_delta(old, new, work)
            if work < 0:
                counts.update(lines_added=None, lines_deleted=None)
            else:
                counts["lines_added"] += added
                counts["lines_deleted"] += deleted
    return counts


def _number(value):
    return type(value) is int or (type(value) is float and isfinite(value))


def _stats(values, assigned):
    return {
        "n": len(values),
        "assigned": assigned,
        "median": median(values) if values else None,
        "min": min(values, default=None),
        "max": max(values, default=None),
        "total": sum(values) if values else None,
    }


def _completion(rows):
    return {"passed": sum(row["status"] == "passed" for row in rows), "total": len(rows)}


def _identity(row):
    return row.get("task"), row.get("trial")


def _check_totals(row):
    tests = row.get("tests") or {}
    return {group: score["total"] for group, score in tests.items()}


def _check_summary(rows):
    scored = [row for row in rows if row.get("tests")]
    groups = {"f2p", "p2p"}
    for row in scored:
        groups.update(row["tests"])
    result = {}
    for group in sorted(groups):
        scores = [row["tests"][group] for row in scored if group in row["tests"]]
        result[group] = {"passed": sum(score["passed"] for score in scores),
                         "total": sum(score["total"] for score in scores)}
        if group == "local":
            result["local_coverage"] = sum(score["total"] > 0 for score in scores)
    return result


def summary(rows, *, include_checks=True):
    """Summarize measured values over all assigned attempts."""
    rows = list(rows)
    first = {}
    for row in rows:
        task, trial = _identity(row)
        if task not in first or (trial is not None and
                                 str(trial) < str(first[task].get("trial"))):
            first[task] = row
    result = {
        "completion": _completion(rows),
        "first_attempt": _completion(list(first.values())),
        "timeouts": sum(row["status"] == "timeout" or row.get("execution_status") == "timeout" for row in rows),
        "infrastructure_failures": sum(row["status"] not in _SCORED for row in rows),
    }
    if include_checks:
        result.update(_check_summary(rows))
    for key, _ in METRICS:
        values = [row[key] for row in rows if _number(row.get(key)) and row[key] >= 0]
        result[key] = _stats(values, len(rows))
    passed = result["completion"]["passed"]
    spend = result["cost_usd"]
    result["cost_per_completion"] = spend["total"] / passed if passed and spend["n"] == len(rows) else None
    return result


def _legacy_regressed(left, right):
    """Validate repeat-level flags written before task-level comparison."""
    if left["status"] == "passed" and right["status"] != "passed":
        return True
    left_totals, right_totals = _check_totals(left), _check_totals(right)
    for group in left_totals.keys() & right_totals.keys():
        if left_totals[group] != right_totals[group]:
            continue
        previous, current = left["tests"][group], right["tests"][group]
        if current["passed"] < previous["passed"]:
            return True
    old_failures, new_failures = left.get("failed_checks"), right.get("failed_checks")
    return (old_failures is not None and new_failures is not None
            and bool(set(new_failures) - set(old_failures)))


def _complete_check_ids(row):
    checks = row.get("failed_checks")
    scores = row.get("tests") or {}
    if (row.get("coverage") or {}).get("failed_checks") not in (None, "measured"):
        return False
    if not isinstance(checks, list) or not scores or len(checks) != len(set(checks)):
        return False
    observed = Counter(check.partition(":")[0] for check in checks)
    return observed == Counter({g: s["total"] - s["passed"] for g, s in scores.items()})


def task_changes(before, after):
    """Compare favorable counts for one fully matched task, irrespective of repeat order."""
    counts = []
    for arm in (before, after):
        totals = Counter({"completions": _completion(arm)["passed"]})
        for row in arm:
            for group, score in (row.get("tests") or {}).items():
                totals[group] += score["passed"]
        counts.append(totals)
    left, right = counts
    # Compare named checks only when every failed case has a distinct recorded ID.
    if all(_complete_check_ids(row) for row in (*before, *after)):
        old, new = (Counter(check for row in arm for check in row["failed_checks"]) for arm in (before, after))
        for check in old.keys() | new.keys():
            left[check], right[check] = len(before) - old[check], len(after) - new[check]
    return {name: (left[name], right[name]) for name in sorted(left.keys() | right.keys())
            if left[name] != right[name]}


def matching_check_coverage(before, after):
    """Compare verifier group coverage for already aligned attempts."""
    return len(before) == len(after) and all(_check_totals(left) == _check_totals(right)
                                            for left, right in zip(before, after))


def _attempt_pairs(before, after):
    before_counts = Counter(map(_identity, before))
    after_counts = Counter(map(_identity, after))
    after_by_id = {_identity(row): row for row in after}
    for left in before:
        identity = _identity(left)
        if None in identity or before_counts[identity] != 1 or after_counts[identity] != 1:
            continue
        yield left, after_by_id[identity]


def align_attempts(before, after):
    """Return candidate attempts in baseline order when every assignment has one unique pair."""
    aligned = [right for _, right in _attempt_pairs(before, after)]
    return aligned if aligned and len(aligned) == len(before) == len(after) else None


def paired(before, after, *, legacy=False):
    """Compare observations for the same unique task and repeat assignments."""
    before, after = list(before), list(after)
    pairs = [(left, right) for left, right in _attempt_pairs(before, after)
             if left["status"] in _SCORED and right["status"] in _SCORED]
    matched = bool(pairs) and len(pairs) == len(before) == len(after)
    if matched:
        aligned_before, aligned_after = zip(*pairs)
        matched = matching_check_coverage(aligned_before, aligned_after)
    result = {"matched": matched, "pairs": len(pairs), "regressions": []}
    if legacy:
        result["regressions"] = sorted({a["task"] for a, b in pairs if matched and _legacy_regressed(a, b)})
    else:
        result["improvements"] = []
        if matched:
            by_task = {}
            for a, b in pairs:
                left, right = by_task.setdefault(a["task"], ([], []))
                left.append(a)
                right.append(b)
            for task in sorted(by_task):
                changes = task_changes(*by_task[task])
                if any(b < a for a, b in changes.values()):
                    result["regressions"].append(task)
                if any(b > a for a, b in changes.values()):
                    result["improvements"].append(task)
    for key, _ in METRICS:
        result[key] = None
        if matched and all(_number(left.get(key)) and _number(right.get(key)) and left[key] >= 0 and right[key] >= 0
                           for left, right in pairs):
            result[key] = _stats([right[key] - left[key] for left, right in pairs], len(pairs))
    return result
