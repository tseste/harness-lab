"""Explain the public observations in a saved Harness Lab report."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

from .codex_telemetry import EVENT_TYPES as CODEX_EVENTS, ITEM_TYPES as CODEX_ITEMS
from .measurement import paired, task_changes
from .trace_actions import valid_actions
from .opencode_telemetry import EVENT_TYPES as OPENCODE_EVENTS


_ARMS = ("baseline", "candidate")
_OUTCOMES = {
    "passed": "The verifier recorded a completion.",
    "failed": "The verifier rejected the result. A repeated check can indicate a recurring gap in the submitted result.",
    "timeout": "The recorded time limit may have cut work short. The record cannot show what more time would have changed.",
    "setup_error": "Setup failed, so a prerequisite or configuration issue may have blocked the attempt.",
    "error": "Agent execution failed. This could reflect a harness, provider, or process problem.",
    "grader_error": "Verifier execution failed. A verifier or environment problem may have prevented a score.",
    "artifact_error": "An artifact error occurred. Collection or recording may have failed.",
    "unknown": "The saved record provides insufficient evidence to classify this outcome.",
}
_COVERAGE = ("measured", "partial", "unknown", "not_run")
_GROUPS = ("f2p", "p2p", "local")
_ID = r"[\w.+@:-]+(?:/[\w.+@:-]+)*"
_CHECK = r"(?:f2p|p2p|local):[\w-]+(?:#\d+)?"
_TRACE_FIELDS = {
    "codex_jsonl": {"events": CODEX_EVENTS | {"invalid", "other", "missing"}, "items": CODEX_ITEMS | {"other"}},
    "opencode_jsonl": {"events": OPENCODE_EVENTS | {"invalid", "other", "missing"}},
    "responses_api": {"": {"requests", "model_responses_observed", "incomplete_observations"}},
}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("Expected finite JSON numbers")


def _identifier(value, pattern=_ID):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _code(label):
    visible = "".join(char if char.isprintable() else ascii(char)[1:-1] for char in label)
    ticks = "`" * (1 + max(map(len, re.findall(r"`+", visible)), default=0))
    if visible.startswith(("`", " ")) or visible.endswith(("`", " ")):
        return f"{ticks} {visible} {ticks}"
    return f"{ticks}{visible}{ticks}"


def _validate_attempt(row, index):
    pointer = f"/attempts/{index}"
    if not isinstance(row, dict):
        raise ValueError(f"Expected an object at {pointer}")
    if not isinstance(row.get("task"), str) or not row["task"]:
        raise ValueError(f"Invalid or missing task at {pointer}/task")
    for key in ("attempt_id", "trial"):
        if not _identifier(row.get(key)):
            raise ValueError(f"Invalid or missing identifier at {pointer}/{key}")
    if row.get("arm") not in _ARMS:
        raise ValueError(f"Invalid or missing arm at {pointer}/arm")
    status = row.get("status")
    if status is not None and not _identifier(status, r"[a-z_]+"):
        raise ValueError(f"Invalid status at {pointer}/status")
    checks = row.get("failed_checks")
    if checks is not None and (not isinstance(checks, list) or not all(_identifier(check, _CHECK) for check in checks)):
        raise ValueError(f"Invalid failed-check identifiers at {pointer}/failed_checks")
    tests = row.get("tests")
    if tests is not None:
        if not isinstance(tests, dict):
            raise ValueError(f"Invalid scores at {pointer}/tests")
        for group, score in tests.items():
            if (group not in _GROUPS or not isinstance(score, dict)
                    or any(type(score.get(key)) is not int for key in ("passed", "total"))
                    or not 0 <= score["passed"] <= score["total"]):
                raise ValueError(f"Invalid scores at {pointer}/tests")

    coverage, trace = row.get("coverage"), row.get("trace")
    if coverage is not None and (not isinstance(coverage, dict) or any(
        key in coverage and coverage[key] not in _COVERAGE for key in ("trace", "failed_checks")
    )):
        raise ValueError(f"Invalid evidence coverage at {pointer}/coverage")
    if trace is not None and not isinstance(trace, dict):
        raise ValueError(f"Invalid trace summary at {pointer}/trace")


def _group(data):
    if not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("Expected a Harness Lab report with schema 1")
    rows = data.get("attempts")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a non-empty array at /attempts")
    if not isinstance(data.get("measurement"), dict) or "paired" not in data["measurement"]:
        raise ValueError("Missing saved qualification at /measurement/paired")
    groups, assignments, ids = defaultdict(list), set(), set()
    for index, row in enumerate(rows):
        _validate_attempt(row, index)
        task, arm, trial = (row[key] for key in ("task", "arm", "trial"))
        if row["attempt_id"] in ids or (task, arm, trial) in assignments:
            raise ValueError(f"Duplicate attempt ID or assignment at /attempts/{index}")
        ids.add(row["attempt_id"])
        assignments.add((task, arm, trial))
        groups[task, arm].append(index)
    arms, tasks = defaultdict(list), defaultdict(dict)
    for (task, arm), indices in groups.items():
        tasks[task][arm] = indices
        arms[arm].extend(indices)
    measurement = data["measurement"]
    saved_tasks = measurement.get("tasks")
    if not isinstance(saved_tasks, dict) or set(saved_tasks) != set(tasks):
        raise ValueError("Saved task assignments at /measurement/tasks conflict with the attempts")
    for task, assigned_arms in tasks.items():
        _verify_completions(rows, assigned_arms, saved_tasks[task], "/measurement/tasks")
    _verify_completions(rows, arms, measurement.get("arms"), "/measurement/arms")
    return rows, groups


def _verify_completions(rows, arms, saved, pointer):
    if not isinstance(saved, dict) or set(saved) != set(arms):
        raise ValueError(f"Saved arm assignments at {pointer} conflict with the attempts")
    for arm, indices in arms.items():
        completion = saved[arm].get("completion") if isinstance(saved[arm], dict) else None
        if (not isinstance(completion, dict)
                or any(type(completion.get(key)) is not int for key in ("passed", "total"))
                or completion["total"] != len(indices)
                or completion["passed"] != sum(_status(rows[i]) == "passed" for i in indices)):
            raise ValueError(f"Saved completion totals at {pointer}/{arm}/completion conflict with the attempts")


def _status(row):
    status = row.get("status")
    return status if status in _OUTCOMES else "unknown"


def _evidence(indices):
    return ", ".join(f"[attempt {i + 1}](#attempt-{i})" for i in indices)


def _trace_coverage(row):
    coverage = (row.get("coverage") or {}).get("trace", "unknown")
    trace = row.get("trace") or {}
    if coverage in ("measured", "partial") and not trace:
        return "unknown"
    if coverage == "measured":
        if row.get("execution_status") in ("error", "timeout") or _status(row) in ("error", "timeout"):
            return "partial"
        if trace.get("actions_complete") is False or ("actions" in trace and not valid_actions(trace["actions"])):
            return "partial"
    return coverage


def _observed_coverage(rows, indices):
    states = [_trace_coverage(rows[i]) for i in indices]
    return ", ".join(f"{states.count(state)}/{len(indices)} {state}" for state in _COVERAGE if state in states)


def _finding(rows, indices, assigned, observation, interpretation=""):
    line = (f"- {observation} **{len(indices)}/{assigned}** assigned attempts. "
            f"Evidence {_evidence(indices)}. Trace coverage {_observed_coverage(rows, indices)}.")
    return f"{line} {interpretation}" if interpretation else line


def _final_changes(row):
    coverage = (row.get("coverage") or {}).get("files_touched")
    count = row.get("files_touched")
    return count if type(count) is int and count >= 0 and coverage in (None, "measured") else None


def _behavior(rows, indices, *, across_tasks=False):
    """Describe only observed actions in verifier failures, independently of other arms."""
    failed = [i for i in indices if _status(rows[i]) == "failed"]
    if not failed:
        return
    missing, untested, repeated = [], [], []
    for i in failed:
        row = rows[i]
        trace = row.get("trace") or {}
        actions = trace.get("actions")
        if (_trace_coverage(row) != "measured" or trace.get("actions_complete") is not True
                or not valid_actions(actions)):
            missing.append(i)
            continue
        after_edit = False
        for action in actions:
            if action == "edit":
                after_edit = True
            elif action.startswith("test_"):
                after_edit = False
        if after_edit:
            untested.append(i)
        if actions.count("test_failed") >= 2:
            repeated.append(i)
    for affected, label, limit in (
        (untested, "Failed attempts with no recognized test after the last recorded edit",
         "A verification step may be missing. Wrappers, shell edits and external tests can go unobserved."),
        (repeated, "Repeated failing test commands in failed attempts",
         "At least two recognized test commands returned nonzero. They may exercise different tests."),
        (missing, "Failed attempts without usable action order",
         "These attempts are excluded from behavioral claims, but remain in the denominator."),
    ):
        if not affected:
            continue
        if across_tasks:
            tasks = sorted({rows[i]["task"] for i in affected})
            if len(tasks) < 2 or affected is missing:
                continue
            label += " across " + ", ".join(map(_code, tasks))
        yield _finding(rows, affected, len(indices), label, limit)


def _findings(rows, groups):
    for arm in _ARMS:
        indices = [i for i, row in enumerate(rows) if row["arm"] == arm]
        recurring = list(_behavior(rows, indices, across_tasks=True))
        if recurring:
            yield f"## Patterns across tasks · {arm}"
            yield ""
            yield from recurring
            yield ""
    for (task, arm), indices in sorted(groups.items()):
        assigned = len(indices)
        outcomes, checks, unknown_checks = defaultdict(list), defaultdict(list), []
        for i in indices:
            row = rows[i]
            outcomes[_status(row)].append(i)
            failures = set(row.get("failed_checks") or ())
            for check in failures:
                checks[check].append(i)
            coverage = (row.get("coverage") or {}).get("failed_checks")
            scores = row.get("tests") or {}
            if (coverage in ("unknown", "partial", "not_run") or row.get("failed_checks") is None
                    or any(sum(check.startswith(group + ":") for check in failures)
                           < score["total"] - score["passed"] for group, score in scores.items())):
                unknown_checks.append(i)
        yield f"## {_code(task)} · {arm}"
        yield ""
        yield f"Verified completions **{len(outcomes.get('passed', ()))}/{assigned}**."
        yield ""
        for status, affected in sorted(outcomes.items()):
            yield _finding(rows, affected, assigned, f"Recorded outcome `{status}`", _OUTCOMES[status])
        timeouts = [i for i in indices if rows[i].get("execution_status") == "timeout" and _status(rows[i]) != "timeout"]
        if timeouts:
            yield _finding(rows, timeouts, assigned, "Execution timeout alongside a different final outcome")
        co_failures = defaultdict(list)
        for check, affected in sorted(checks.items()):
            co_failures[tuple(affected)].append(check)
        for affected, labels in sorted(co_failures.items(), key=lambda item: (-len(item[0]), item[1])):
            names = ", ".join(f"`{label}`" for label in labels)
            yield _finding(rows, affected, assigned, f"Recorded failed checks {names}",
                           "A shared result defect or verifier dependency could account for these failures. "
                           "The check IDs and trace counts alone cannot determine the cause.")
        if unknown_checks:
            yield _finding(rows, unknown_checks, assigned, "Failed check IDs unknown or incomplete",
                           "Recorded check frequencies may undercount failures.")
        yield from _behavior(rows, indices)
        failed = outcomes.get("failed", ())
        unchanged = [i for i in failed if _final_changes(rows[i]) == 0]
        if unchanged:
            yield _finding(rows, unchanged, assigned, "Failed attempts with zero changed files in the final diff",
                           "Missing a required workspace change could explain these failures. "
                           "The final diff cannot show reverted edits.")
            unknown_diff = [i for i in failed if _final_changes(rows[i]) is None]
            if unknown_diff:
                yield _finding(rows, unknown_diff, assigned, "Failed attempts with unknown final diff coverage")
        yield ""


def _qualified(saved, rows):
    """Validate the saved decision under its original policy, including older schema-1 files."""
    if not isinstance(saved, dict) or type(saved.get("matched")) is not bool or type(saved.get("pairs")) is not int:
        raise ValueError("Invalid saved comparison")
    arms = defaultdict(list)
    for row in rows:
        observed = {key: row.get(key) for key in ("task", "trial", "tests", "failed_checks", "coverage")}
        arms[row["arm"]].append({**observed, "status": _status(row)})
    legacy = "improvements" not in saved
    replayed = paired(arms["baseline"], arms["candidate"], legacy=legacy)
    keys = ("matched", "pairs", "regressions") if legacy else ("matched", "pairs", "regressions", "improvements")
    if any(saved.get(key) != replayed[key] for key in keys):
        raise ValueError("Saved comparison conflicts with the attempts")
    return saved["matched"]


def _comparison(data, rows, groups):
    arms = {arm for _, arm in groups}
    tasks = sorted({task for task, _ in groups})
    saved = data["measurement"]["paired"]
    partial = data["measurement"].get("task_pairs")
    if partial is not None and (saved is not None or not isinstance(partial, dict)
                                or not partial or not set(partial) < set(tasks)):
        raise ValueError("Invalid partial task comparison")
    if arms == {"baseline"} and saved is None and partial is None:
        if any(row.get("isolation") == "exploratory" for row in rows):
            yield "The saved baseline includes exploratory attempts with unverified isolation."
            yield ""
        return
    yield "## Saved comparison"
    yield ""
    if saved is None and partial is None:
        yield ("Exploratory or unqualified comparison. The saved `/measurement/paired` is null, "
               "so the task findings describe each arm separately.")
        yield ""
        return
    profiles = {row["profile"] for row in rows if isinstance(row.get("profile"), str)}
    if (arms != set(_ARMS) or data.get("matched_coverage") is False or data.get("comparison_warning")
            or len(profiles) > 1):
        raise ValueError("Saved comparison has contradictory qualification fields")

    if saved is not None:
        matched = _qualified(saved, rows)
        scopes = saved.get("tasks")
        if not isinstance(scopes, dict) or set(scopes) != set(tasks):
            raise ValueError("Saved comparison has inconsistent tasks at /measurement/paired/tasks")
    else:
        matched, scopes = False, partial
    if matched:
        yield f"Comparable overall on **{saved['pairs']}/{len(rows) // 2}** assigned trial pairs."
    else:
        yield "Overall pairing is unavailable. The saved report qualifies comparisons by task below."
    yield ("Counts show baseline → candidate across repeats. Repeat IDs check coverage. "
           "Observed differences cannot establish a causal effect.")
    yield ""
    for task in tasks:
        if task not in scopes:
            yield f"- {_code(task)} has no qualified paired result."
            continue
        baseline, candidate = (groups.get((task, arm), []) for arm in _ARMS)
        indices = baseline + candidate
        if any(rows[i].get("isolation") == "exploratory" for i in indices):
            raise ValueError("Saved comparison includes exploratory attempts")
        if partial and any(rows[i].get("isolation") != "verified" for i in indices):
            raise ValueError("Partial comparison requires verified task isolation")
        if not _qualified(scopes[task], [rows[i] for i in indices]):
            if matched or partial:
                raise ValueError("Inconsistent task qualification")
            yield f"- {_code(task)} has no qualified paired result."
            continue
        left, right = [rows[i] for i in baseline], [rows[i] for i in candidate]
        changes = task_changes(left, right)
        improvements, regressions = [], []
        for name, (old, new) in changes.items():
            label = f"{name} passes" if ":" in name else name
            (improvements if new > old else regressions).append(f"{_code(label)} {old} → {new}")
        passed = [sum(_status(row) == "passed" for row in arm) for arm in (left, right)]
        yield (f"- {_code(task)} verified completions **{passed[0]}/{len(left)} → {passed[1]}/{len(right)}**. "
               f"Evidence {_evidence(indices)}. Trace coverage {_observed_coverage(rows, indices)}.")
        for direction, observations in (("Improvements", improvements), ("Regressions", regressions)):
            if observations:
                yield f"  - {direction} · " + ", ".join(observations)
    yield ""


def _trace_details(row):
    trace = row.get("trace") or {}
    for source, groups in _TRACE_FIELDS.items():
        summary = trace.get(source)
        if not isinstance(summary, dict):
            continue
        for group, keys in groups.items():
            counters = summary.get(group) if group else summary
            if isinstance(counters, dict):
                counts = [f"`{key}` {counters[key]}" for key in sorted(keys & counters.keys())
                          if type(counters[key]) is int and counters[key] >= 0]
                if counts:
                    yield f"`{source}` {group + ' ' if group else ''}(" + ", ".join(counts) + ")"


def _evidence_records(rows):
    yield "## Evidence records"
    yield ""
    yield ("Pointers locate values within the analyzed JSON. Trace summaries record counts and coverage. "
           "Action labels, when present, follow recorded tool completion order. They cannot establish intent or cause.")
    yield ""
    for i, row in enumerate(rows):
        pointer = f"/attempts/{i}"
        yield f'- <a id="attempt-{i}"></a>**Attempt {i + 1}** · `{row["attempt_id"]}` · `{pointer}` · `{row["trial"]}`'
        yield f"  - Saved outcome `{_status(row)}`."
        scores = row.get("tests") or {}
        if scores:
            totals = ", ".join(f"`{group}` {score['passed']}/{score['total']}" for group, score in sorted(scores.items()))
            yield f"  - Verifier scores at `{pointer}/tests` · {totals}."
        if row.get("failed_checks"):
            checks = ", ".join(f"`{check}`" for check in sorted(set(row["failed_checks"])))
            yield f"  - Failed checks at `{pointer}/failed_checks` · {checks}."
        if (count := _final_changes(row)) is not None:
            yield f"  - Changed files in the final diff at `{pointer}/files_touched` · {count}."
        actions = (row.get("trace") or {}).get("actions")
        if actions and valid_actions(actions):
            yield f"  - Recorded actions at `{pointer}/trace/actions` · " + " → ".join(actions) + "."
        details = " · ".join(_trace_details(row))
        trace_coverage = _trace_coverage(row)
        yield (f"  - Trace coverage `{trace_coverage}`. Observed at `{pointer}/trace` · {details}."
               if details else f"  - Trace coverage `{trace_coverage}`. No event or response counts available.")
    yield ""


def render(data):
    rows, groups = _group(data)
    return "\n".join((
        "# Harness Lab offline analysis", "",
        *_comparison(data, rows, groups),
        *_findings(rows, groups),
        *_evidence_records(rows),
    ))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="harness-lab analyze", description=__doc__, allow_abbrev=False)
    parser.add_argument("file", type=Path, help="Native attempts JSON or endpoint report.json.")
    source = parser.parse_args(argv).file
    try:
        if not source.is_file():
            raise ValueError("Expected a saved report file")
        data = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_invalid_constant)
        report = render(data)
    except (OSError, ValueError, RecursionError) as error:
        parser.exit(1, f"harness-lab analyze: {error}\n")
    print(report, end="")
    return 0
