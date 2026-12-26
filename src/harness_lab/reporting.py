"""Publish redacted attempt records and render shared measurement tables."""

from collections import defaultdict
from math import isfinite
import re

from .codex_telemetry import EVENT_TYPES, ITEM_TYPES, QUOTA_FIELDS
from .trace_actions import valid_actions
from .measurement import METRICS, paired, summary
from .opencode_telemetry import EVENT_TYPES as OPENCODE_EVENTS


_METRIC_KEYS = {key for key, _ in METRICS}
_GROUPS = ("f2p", "p2p", "local")
_CHECK_LABELS = {"f2p": "F2P", "p2p": "P2P", "local": "Local"}
_COVERAGE_KEYS = _METRIC_KEYS | {"setup_sha256", "quota", "failed_checks", "trace"}
_TOTALS = {
    "agent_seconds", "tokens", "input_tokens", "output_tokens", "cached_input_tokens",
}
_SHA = r"[0-9a-f]{64}"
_NAME = r"[\w.@:+-]+"
_EVIDENCE = r"[0-9a-f]{32}/problem-[0-9]+-(?:baseline|candidate)-trial-[0-9]{3,}"
_FAILURE_REASONS = {
    "setup_error": "Attempt setup failed.",
    "error": "Agent execution failed.",
    "timeout": "Agent exceeded the time limit.",
    "grader_error": "Verifier execution failed.",
    "failed": "One or more checks failed.",
}
_OBSERVATIONS = {
    "Project instructions": rf"(?P<label>AGENTS\.md context)(?P<digest> \(SHA-256 {_SHA}\))",
    "Selected AGENTS.md": (r"(?P<label>Full text observed|Full text absent from rendered instructions|"
                           rf"Selected file contains no instruction text)(?P<digest> \(SHA-256 {_SHA}\))"),
    "Prompt skills": rf"(?P<label>{_NAME})",
    "Discovered skills": rf"(?P<label>{_NAME}) \((?P<scope>{_NAME}), .*?\)(?P<digest> \(SHA-256 {_SHA}\))?",
    "Hooks": rf"(?P<label>{_NAME}) \(.*?, (?P<scope>{_NAME}), SHA-256 (?P<hash>{_SHA})\)",
    "Local plugins": rf"(?P<label>{_NAME}(?: \({_NAME}\))?)",
}


def _object(value):
    return value if isinstance(value, dict) else {}


def _amount(value):
    if type(value) is int or (type(value) is float and isfinite(value)):
        return value if value >= 0 else None
    return None


def _amounts(value, fields):
    data = _object(value)
    return {key: data[key] for key in sorted(fields) if _amount(data.get(key)) is not None}


def _text(value, pattern):
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else None


def _trace(value, attempt_id):
    trace = _object(value)
    result = {}
    if attempt_id:
        result["reference"] = f"{attempt_id}#trace"
    if valid_actions(trace.get("actions")):
        result["actions"] = trace["actions"]
        result["actions_complete"] = trace.get("actions_complete") is True
    if isinstance(trace.get("codex_jsonl"), dict):
        codex = trace["codex_jsonl"]
        result["codex_jsonl"] = {
            "sha256": _text(codex.get("sha256"), _SHA),
            "events": _amounts(codex.get("events"), EVENT_TYPES | {"other", "missing", "invalid"}),
            "items": _amounts(codex.get("items"), ITEM_TYPES | {"other"}),
            "tool_count_complete": codex.get("tool_count_complete") is True,
        }
    if isinstance(trace.get("opencode_jsonl"), dict):
        opencode = trace["opencode_jsonl"]
        result["opencode_jsonl"] = {
            "sha256": _text(opencode.get("sha256"), _SHA),
            "events": _amounts(opencode.get("events"), OPENCODE_EVENTS | {"other", "missing", "invalid"}),
            "tool_count_complete": opencode.get("tool_count_complete") is True,
        }
    if isinstance(trace.get("responses_api"), dict):
        result["responses_api"] = _amounts(
            trace["responses_api"], {"requests", "model_responses_observed", "incomplete_observations"},
        )
    return result or None


def _observed(value):
    observations = {}
    for kind, entries in _object(value).items():
        if kind not in _OBSERVATIONS:
            continue
        if not isinstance(entries, (tuple, list)):
            observations[kind] = None
            continue
        safe = []
        for item in entries:
            match = re.fullmatch(_OBSERVATIONS[kind], item) if isinstance(item, str) else None
            if match:
                parts = match.groupdict()
                label = parts["label"]
                if scope := parts.get("scope"):
                    label += f" ({scope})"
                if digest := parts.get("hash"):
                    label += f" (SHA-256 {digest})"
                safe.append(label + (parts.get("digest") or ""))
        observations[kind] = sorted(set(safe))
    return observations


def _skill_exposure(value):
    exposure = _object(value)
    matches = exposure.get("matches")
    return {
        "name": _text(exposure.get("name"), _NAME),
        "status": _text(exposure.get("status"), r"unknown|missing|duplicate|not_in_prompt|mismatch|available"),
        "invocation": _text(exposure.get("invocation"), r"unknown|observed|not_observed") or "unknown",
        "matches": [
            {"name": _text(entry.get("name"), _NAME), "scope": _text(entry.get("scope"), _NAME),
             "sha256": _text(entry.get("sha256"), _SHA)}
            for entry in (matches if isinstance(matches, (list, tuple)) else ()) if isinstance(entry, dict)
        ],
    }


def _failure_reason(record):
    status = record.get("status")
    if status == "error" and type(code := record.get("exit_code")) is int and code != 0:
        return f"Agent process exited with code {code}."
    if status == "grader_error" and record.get("execution_status") == "timeout":
        return "Agent exceeded the time limit and verifier execution failed."
    return _FAILURE_REASONS.get(status)


def public_attempt(row):
    """Keep only measurement fields and structured references, with no raw process output."""
    record = {
        key: row[key]
        for key in ("run_id", "attempt_id", "task", "trial", "arm", "profile", "isolation",
                    "status", "execution_status", "sequence", "exit_code")
        if key in row and (row[key] is None or type(row[key]) in (str, int))
    }
    record.update({key: _amount(row.get(key)) for key, _ in METRICS})
    record["setup_sha256"] = _text(row.get("setup_sha256"), _SHA)
    checks = _object(row.get("tests"))
    record["tests"] = {
        group: {"passed": score["passed"], "total": score["total"]}
        for group in _GROUPS
        if len(score := _amounts(checks.get(group), {"passed", "total"})) == 2
    } or None
    if isinstance(groups := row.get("grading_groups"), (list, tuple)):
        record["grading_groups"] = [group for group in groups if group in _GROUPS]
    failures = row.get("failed_checks")
    record["failed_checks"] = (
        [failure for failure in failures if _text(failure, r"(?:f2p|p2p|local):[\w-]+(?:#\d+)?")]
        if isinstance(failures, (list, tuple)) else None
    )
    record["trace"] = _trace(row["trace"], record.get("attempt_id")) if isinstance(row.get("trace"), dict) else None
    record["quota"] = _amounts(row.get("quota"), QUOTA_FIELDS) or None
    record["coverage"] = {
        key: state for key, state in _object(row.get("coverage")).items()
        if key in _COVERAGE_KEYS and state in ("measured", "unknown", "partial", "not_run")
    }
    if "observed" in row:
        record["observed"] = _observed(row["observed"])
    if "prompt_skills" in row:
        catalog = row["prompt_skills"]
        record["prompt_skills"] = None
        if isinstance(catalog, (list, tuple)):
            record["prompt_skills"] = sorted({
                name for entry in catalog if (name := _text(_object(entry).get("name"), _NAME))
            })
    if isinstance(row.get("skill_exposure"), dict):
        record["skill_exposure"] = _skill_exposure(row["skill_exposure"])
    if reason := _failure_reason(record):
        record["failure_reason"] = reason
        evidence = _text(row.get("evidence"), _EVIDENCE)
        record["evidence"] = evidence if evidence == record.get("attempt_id") else None
    return record


def build_report(rows, *, comparable, task_perspectives=None, qualified_tasks=()):
    """Summarize every assigned observation, with paired statistics where coverage allows."""
    arms = defaultdict(list)
    tasks = defaultdict(lambda: defaultdict(list))
    perspectives = defaultdict(lambda: defaultdict(list))
    task_perspectives = task_perspectives or {}
    for row in rows:
        arm = row.get("arm", "baseline")
        arms[arm].append(row)
        task = row["task"]
        tasks[task][arm].append(row)
        for perspective in sorted(set(task_perspectives.get(task, ()))):
            perspectives[perspective][arm].append(row)
    differences = None
    if comparable and "baseline" in arms and "candidate" in arms:
        differences = paired(arms["baseline"], arms["candidate"])
        differences["tasks"] = {
            task: paired(task_arms.get("baseline", ()), task_arms.get("candidate", ()))
            for task, task_arms in tasks.items()
        }
    result = {
        "arms": {arm: summary(arms[arm], include_checks=False) for arm in sorted(arms)},
        "tasks": {task: {arm: summary(task_arms[arm]) for arm in sorted(task_arms)}
                  for task, task_arms in tasks.items()},
        "paired": differences,
    }
    if not comparable and qualified_tasks:
        # Keep the suite unqualified, including for readers of earlier schema-1 files.
        result["task_pairs"] = {
            task: paired(tasks[task]["baseline"], tasks[task]["candidate"]) for task in sorted(qualified_tasks)
        }
    if perspectives:
        result["perspectives"] = {
            perspective: {arm: summary(perspective_arms[arm], include_checks=False) for arm in sorted(perspective_arms)}
            for perspective, perspective_arms in sorted(perspectives.items())
        }
    return result


def _display(value, *, signed=False):
    if value is None:
        return "—"
    if type(value) is int:
        return f"{value:+d}" if signed else str(value)
    if value == 0:
        return "0"
    return f"{value:+.5g}" if signed else f"{value:.5g}"


def _table(headers, rows):
    def line(cells):
        return "| " + " | ".join(str(cell).replace("|", r"\|").replace("\n", " ") for cell in cells) + " |"

    return [
        line(headers), line("---" for _ in headers), *(line(row) for row in rows),
    ]


def _score(score):
    return f"{score['passed']}/{score['total']}"


def _attempts(rows):
    headers = ("Task", "Arm", "Attempt", "Outcome", "Verified checks",
               "Files touched (final diff)", "Lines added / deleted",
               "Binary files", "Tokens total / input / output / cached input", "Agent / setup / grading (s)",
               "End-to-end (s)", "Tool calls", "Agent turns", "Spend (USD)")
    tasks_with_local = {row["task"] for row in rows if "local" in (row.get("tests") or {})}
    table = []
    for row in rows:
        def display_metrics(*keys):
            return " / ".join(_display(row.get(key)) for key in keys)

        tests = row.get("tests") or {}
        groups = list(row.get("grading_groups") or ("f2p", "p2p"))
        if row["task"] in tasks_with_local and "local" not in groups:
            groups.append("local")
        checks = " · ".join(f"{_CHECK_LABELS[group]} {_score(score) if (score := tests.get(group)) else '—'}"
                            for group in groups)
        outcome = row["status"]
        if reason := row.get("failure_reason"):
            outcome += f"<br>{reason}"
        if evidence := row.get("evidence"):
            outcome += f"<br>`{evidence}`"
        table.append((
            row["task"], row.get("arm", "baseline"), row.get("trial") or "—", outcome, checks,
            display_metrics("files_touched"), display_metrics("lines_added", "lines_deleted"),
            display_metrics("binary_files"), display_metrics("tokens", "input_tokens", "output_tokens",
                                                            "cached_input_tokens"),
            display_metrics("agent_seconds", "setup_seconds", "grading_seconds"),
            display_metrics("trial_seconds"), display_metrics("tool_calls"), display_metrics("agent_turns"),
            display_metrics("cost_usd"),
        ))
    return _table(headers, table)


def _stats(measure, *, total=False, signed=False):
    measured = f"n={measure['n']}/{measure['assigned']}"
    if not measure["n"]:
        return f"— ({measured})"
    middle, low, high = (_display(measure[key], signed=signed) for key in ("median", "min", "max"))
    text = f"{middle} ({low} to {high}, {measured})"
    if total:
        text += f"<br>Total {_display(measure['total'])}"
    return text


def _economics(result):
    spend = result["cost_usd"]
    if spend["n"]:
        measured = f"{_display(spend['total'])} USD measured ({spend['n']}/{spend['assigned']} attempts)"
    else:
        measured = f"Spend unavailable (0/{spend['assigned']} attempts)"
    if not result["completion"]["passed"]:
        delivery = "no verified delivery"
    elif result["cost_per_completion"] is None:
        delivery = "cost per verified completion unavailable"
    else:
        delivery = f"{_display(result['cost_per_completion'])} USD per verified completion"
    return f"{measured}<br>{delivery}"


def _summary_table(arms, *, show_delivery=False):
    headers = ("Metric", *(arm.capitalize() for arm in arms))
    rows = []
    if show_delivery:
        rows.append(("Verified completions", *(_score(result["completion"]) for result in arms.values())))
    rows.extend((label.capitalize(), *(_stats(result[key], total=key in _TOTALS) for result in arms.values()))
                for key, label in METRICS)
    rows.append(("Spend and delivery", *(_economics(result) for result in arms.values())))
    return _table(headers, rows)


def _comparison_table(differences, scopes):
    sections = {"Overall": differences} if differences else {}
    if not differences or len(scopes) > 1:
        sections.update({f"Task {name}": task for name, task in scopes.items()})
    rows = [
        (label.capitalize(), *(_stats(scope[key], signed=True) if scope[key] is not None else "—"
                               for scope in sections.values()))
        for key, label in METRICS if any(scope[key] is not None for scope in sections.values())
    ]
    return _table(("Metric", *sections), rows) if rows else ["Comparable measurements unavailable."]


def render_measurements(data, rows):
    """Render the outcome headline, observed metrics, coverage and economics after the title."""
    rows = list(rows)
    arms = data["arms"]
    outcome_rows = []
    for arm, result in arms.items():
        partial = sum(row.get("arm", "baseline") == arm and row["status"] != "passed"
                      and any(score["passed"] for score in (row.get("tests") or {}).values()) for row in rows)
        outcome_rows.append((
            arm.capitalize(), _score(result["completion"]), _score(result["first_attempt"]), partial,
            result["timeouts"], result["infrastructure_failures"],
        ))
    lines = ["## Outcomes", "",
             *_table(("Arm", "Verified completions", "First attempt", "Incomplete with passing checks",
                      "Timeouts", "Infrastructure failures"), outcome_rows)]
    differences = data["paired"]
    scopes = differences["tasks"] if differences else data.get("task_pairs", {})
    if scopes:
        comparable_tasks = sum(result["matched"] for result in scopes.values())
        for direction in ("regressions", "improvements"):
            names = [f"`{task}`" for task, scope in scopes.items() if scope[direction]]
            observed = ", ".join(names) or ("None observed" if comparable_tasks else "Unavailable")
            lines += ["", f"Task {direction} · {observed} ({comparable_tasks}/{len(data['tasks'])} comparable tasks)"]
        lines += ["", "Directions describe observed completion or check counts across repeats. "
                  "A task can move in both directions on different checks."]
        if not differences:
            lines += ["", "Overall comparison unavailable. Only qualified tasks have differences below."]
    elif "candidate" in arms:
        lines += ["", "Task regressions · Unavailable", "", "Task improvements · Unavailable"]

    lines += ["", "## Attempt measurements", "", *_attempts(rows),
              "", "— indicates an unavailable measurement. Cached input is already included in input tokens."]
    if any(row.get("evidence") for row in rows):
        lines += ["", "Private evidence references are relative to the directory printed by the CLI."]
    lines += [
              "", "## Measurement summary", "",
              "Values show median, observed range, and measured attempts out of assigned attempts.", "",
              *_summary_table(arms)]
    for perspective, perspective_arms in data.get("perspectives", {}).items():
        if perspective_arms == arms:
            lines += ["", f"Perspective `{perspective}` covers all of these attempts."]
        else:
            lines += ["", f"### Perspective `{perspective}`", "",
                      *_summary_table(perspective_arms, show_delivery=True)]
    if len(data["tasks"]) > 1:
        for task, task_arms in data["tasks"].items():
            lines += ["", f"### Task `{task}`", "", *_summary_table(task_arms, show_delivery=True)]
    if scopes:
        lines += ["", "## Paired differences", "", "Resource deltas are candidate minus baseline by task and repeat. "
                  "They do not imply shared randomness between attempts.", "",
                  *_comparison_table(differences, scopes)]
    return "\n".join(lines)
