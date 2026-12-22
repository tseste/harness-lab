"""Fresh Codex measurements with the user's normal profile and project context."""
from __future__ import annotations

import asyncio
from difflib import unified_diff
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
from string import Template
import subprocess
import tempfile
import time

from .evaluation import (GROUPS, SCHEMA, baseline_table, compare_results, comparison_table, copy_input,
                         correctness_metrics, fingerprint, grade, inventory, rate, score_trial, summarize,
                         verifier_score)
from .execution import read_usage
from .grading import GROUP_TIMEOUT_SECONDS

OBSERVATIONS = ("Project instructions", "Prompt skills", "Discovered skills", "Hooks", "Local plugins")
SKILL_LINE = re.compile(r"^- (.+?): .* \(file: .+\)$", re.MULTILINE)
NOTES = "Token totals use counts reported by Codex. Timeouts count as incomplete."


async def config_observations(codex, workspace, overrides):
    """Ask the installed Codex for its view of skills, hooks, and local plugins."""
    cwd = str(workspace)
    queries = {
        1: ("skills/list", {"cwds": [cwd]}),
        2: ("hooks/list", {"cwds": [cwd]}),
        3: ("plugin/list", {"cwds": [cwd], "marketplaceKinds": ["local"]}),
    }
    messages = [
        {"id": 0, "method": "initialize",
         "params": {"clientInfo": {"name": "harness_lab", "version": "0.1.0"},
                    "capabilities": {"experimentalApi": True}}},
        {"method": "initialized"},
        *({"id": key, "method": method, "params": params} for key, (method, params) in queries.items()),
    ]
    results = {}
    seen = set()
    try:
        process = await asyncio.create_subprocess_exec(
            *codex, "app-server", *overrides, cwd=workspace, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024,
        )
    except OSError:
        return results
    try:
        async with asyncio.timeout(8):
            process.stdin.write("".join(json.dumps(message) + "\n" for message in messages).encode())
            await process.stdin.drain()
            while len(seen) < len(queries):
                line = await process.stdout.readline()
                if not line:
                    break
                message = json.loads(line)
                if not isinstance(message, dict):
                    continue
                key = message.get("id")
                if key in queries:
                    seen.add(key)
                    if isinstance(message.get("result"), dict):
                        results[key] = message["result"]
    except (OSError, TimeoutError, ValueError):
        pass
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.communicate()
    return results


def skill_description(skill, workspace):
    path = Path(skill["path"])
    location = "./" + path.relative_to(workspace).as_posix() if path.is_relative_to(workspace) else str(path)
    identity = f"{skill['name']} ({skill['scope']}, {location})"
    try:
        if path.is_file():
            with path.open("rb") as source:
                identity += " (SHA-256 " + hashlib.file_digest(source, "sha256").hexdigest() + ")"
    except OSError:
        pass
    return identity


def observe(codex, workspace, overrides, selected_instructions=None):
    observed = dict.fromkeys(OBSERVATIONS)
    if selected_instructions is not None:
        observed["Selected AGENTS.md"] = None
    try:
        result = subprocess.run([*codex, "debug", "prompt-input", *overrides], cwd=workspace,
                                capture_output=True, timeout=8, check=True)
        messages = json.loads(result.stdout)
        texts = [part["text"] for message in messages for part in message.get("content", [])
                 if part.get("type") == "input_text" and isinstance(part.get("text"), str)]
        instructions = [text.partition("\n")[2] for text in texts if text.startswith("# AGENTS.md instructions")]
        observed["Project instructions"] = tuple(
            "AGENTS.md context (SHA-256 " + hashlib.sha256(text.encode()).hexdigest() + ")" for text in instructions)
        if selected_instructions is not None:
            selected = selected_instructions.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
            digest = hashlib.sha256(selected_instructions).hexdigest()
            if selected:
                marker = "\n" + selected + "\n"
                matched = any(marker in "\n" + text.replace("\r\n", "\n") + "\n" for text in instructions)
                state = "Full text observed" if matched else "Full text absent from rendered instructions"
            else:
                state = "Selected file contains no instruction text"
            observed["Selected AGENTS.md"] = (f"{state} (SHA-256 {digest})",)
        observed["Prompt skills"] = tuple(sorted({
            name for text in texts if text.startswith("<skills_instructions>")
            for name in SKILL_LINE.findall(text)
        }))
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        pass

    discovered = asyncio.run(config_observations(codex, workspace, overrides))
    if "data" in discovered.get(1, {}):
        observed["Discovered skills"] = tuple(sorted({
            skill_description(skill, workspace)
            for entry in discovered[1]["data"] for skill in entry.get("skills", [])
            if skill.get("enabled") and all(isinstance(skill.get(key), str) for key in ("name", "path", "scope"))
        }))
    if "data" in discovered.get(2, {}):
        observed["Hooks"] = tuple(sorted({
            f"{hook['eventName']} ({hook['sourcePath']}, {hook['trustStatus']}, SHA-256 {hook['currentHash']})"
            for entry in discovered[2]["data"] for hook in entry.get("hooks", []) if hook.get("enabled")
        }))
    if "marketplaces" in discovered.get(3, {}):
        observed["Local plugins"] = tuple(sorted({
            f"{plugin['id']} ({plugin['version']})" if plugin.get("version") else plugin["id"]
            for market in discovered[3]["marketplaces"] for plugin in market.get("plugins", [])
            if plugin.get("installed") and plugin.get("enabled")
        }))
    return observed


def execute(codex, workspace, prompt, overrides, timeout, events):
    command = [*codex, "exec", "--ephemeral", "--json", "--color", "never", "--skip-git-repo-check",
               *overrides, "-"]
    started = time.monotonic()
    with events.open("wb") as stdout, events.with_suffix(".stderr").open("wb") as stderr:
        with subprocess.Popen(command, cwd=workspace, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr,
                              start_new_session=os.name != "nt") as process:
            try:
                process.communicate(prompt.encode(), timeout=timeout)
                status = "completed" if process.returncode == 0 else "error"
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                if os.name == "nt":
                    process.kill()
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.communicate()
                if isinstance(error, KeyboardInterrupt):
                    raise
                status = "timeout"
    row = {"status": status, "agent_seconds": time.monotonic() - started, **read_usage(events)}
    if status == "error":
        row["error"] = f"Codex exited with status {process.returncode}."
        for line in events.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and event.get("type") == "turn.failed":
                error = event.get("error")
                message = error.get("message") if isinstance(error, dict) else None
                if isinstance(message, str):
                    row["error"] = message.splitlines()[0][:400] if message else row["error"]
    return row


def grade_native(workspace, verifier, output, python, runtime, *, mode, local_checks=None):
    if mode != "data-only":
        return grade(workspace, verifier, output, python, runtime, mode=mode, local_checks=local_checks)
    # Data-only verifiers run as trusted tests with agent files excluded from imports.
    inventory(workspace)
    output.mkdir()
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    scores = {}
    for group in GROUPS:
        report, log = output / f"{group}.xml", output / f"{group}.log"
        test_file = verifier / f"test_{group}.py"
        command = [str(python), "-I", "-B", "-m", "pytest", "-q", "-c", os.devnull,
                   "--confcutdir", str(verifier), "-p", "no:cacheprovider",
                   str(test_file), f"--junitxml={report}"]
        with log.open("wb") as stream:
            result = subprocess.run(command, cwd=workspace, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                    timeout=GROUP_TIMEOUT_SECONDS)
        scores[group] = verifier_score(group, test_file, report, result.returncode, log)
    return scores


def observation_report(baseline, candidate, heading):
    lines = []
    categories = baseline[0]["observed"]
    arms = [("Baseline", baseline)]
    if candidate is not None:
        arms.append(("Candidate", candidate))
    for label, rows in arms:
        lines += [f"{heading} {label}", ""]
        for key in categories:
            by_value = {}
            for row in rows:
                by_value.setdefault(row["observed"][key], []).append(row["trial"])
            for values, trials in by_value.items():
                shown = ", ".join(values) if values else ("Unavailable" if values is None else "None reported")
                lines.append(f"- **{key}** ({', '.join(trials)}) — {shown}")
        lines.append("")
    if candidate is None:
        return "\n".join(lines)
    lines += [f"{heading} Differences by trial pair", ""]
    comparable = False
    for before, after in zip(baseline, candidate):
        for key in categories:
            old, new = before["observed"][key], after["observed"][key]
            if old is not None and new is not None:
                comparable = True
                added = sorted(set(new) - set(old))
                removed = sorted(set(old) - set(new))
                if added or removed:
                    lines.append(f"- {before['trial']} · {key} — "
                                 + ", ".join([*(f"+ {item}" for item in added), *(f"− {item}" for item in removed)]))
    if lines[-1] == "":
        lines.append("The available observations showed no differences." if comparable else
                     "Configuration comparison was unavailable.")
    return "\n".join(lines)


def problem_results(baseline, candidate, comparison, heading):
    arms = [("Baseline", baseline)]
    if comparison is None:
        summary = summarize(baseline)
        metrics = baseline_table(summary)
        has_local = "local" in summary
    else:
        before, after, matched, _ = comparison
        metrics, _ = comparison_table(before, after, matched)
        has_local = "local" in before or "local" in after
        arms.append(("Candidate", candidate))
    groups = GROUPS
    columns = ["New behavior", "Preservation"]
    if has_local:
        groups += ("local",)
        columns = ["Upstream new behavior", "Upstream preservation", "Local checks"]
    attempts = [f"| Arm | Attempt | Result | {' | '.join(columns)} | Agent time | Tokens |",
                "| --- | --- | --- |" + " ---: |" * (len(groups) + 2)]
    errors = []
    for label, rows in arms:
        for row in rows:
            tests = row["tests"] or {}
            checks = [f"{tests[g]['passed']}/{tests[g]['total']}" if g in tests and tests[g]["total"] else "N/A"
                      for g in groups]
            elapsed = f"{row['agent_seconds']:.2f} s" if row["agent_seconds"] is not None else "N/A"
            tokens = row["tokens"] if row["tokens"] is not None else "N/A"
            attempts.append(f"| {label} | {row['trial']} | {row['status']} | {' | '.join(checks)} | {elapsed} | {tokens} |")
            if row.get("error"):
                errors.append(f"- {label} {row['trial']} — {row['error']}")
    return "\n".join([f"{heading} Results", "", *metrics, "",
                      f"{heading} Attempts", "", *attempts, "",
                      *([*errors, ""] if errors else []),
                      f"{heading} Observed configuration", "",
                      "Codex startup diagnostics expose prompt skills and discoveries from its skill registry.", "",
                      observation_report(baseline, candidate, heading + "#")])


def suite_decision(comparisons):
    regressed = []
    improved = []
    for name, (before, after, matched, _) in comparisons:
        keys = [key for key, _ in correctness_metrics(before, after)]
        if not matched or any(rate(arm[key]) is None for arm in (before, after) for key in keys):
            return "No suite decision. Every problem needs comparable correctness results."
        if any(rate(after[key]) < rate(before[key]) for key in keys):
            regressed.append(name)
        if any(rate(after[key]) > rate(before[key]) for key in keys):
            improved.append(name)
    if regressed:
        return "Keep the baseline. Correctness regressed on " + ", ".join(regressed) + "."
    if improved:
        return "Candidate improved correctness on " + ", ".join(improved) + ". Review the results before adoption."
    if all(rate(after["completion"]) == 1 for _, (_, after, _, _) in comparisons):
        return "Both setups completed every attempt. Review the measured efficiency tradeoffs before adoption."
    return "Correctness tied below full completion. Review the incomplete problems before adoption."


def problem_heading(task):
    provenance = task["provenance"]
    lines = [f"## {task['name']}", "", f"Task inputs SHA-256 `{fingerprint(task['inputs'])}`."]
    if provenance:
        url = f"{provenance['repository']}/tree/{provenance['revision']}/{provenance['upstream_path']}"
        lines[-1] += f" [Pinned upstream problem]({url})"
    return "\n".join(lines)


def write_baseline_report(destination, settings, context, results, suite):
    if suite is None:
        (task, rows), = results
        context.insert(0, f"- Task `{task['name']}` (SHA-256 `{fingerprint(task['inputs'])}`)")
        sections = [problem_results(rows["baseline"], None, None, "##"), NOTES]
    else:
        work, perspective = suite
        context.insert(0, f"- Task `{work}` · Perspective `{perspective}` · "
                          f"{len(results)} problems, {settings['repeats']} repeats per problem")
        baseline = [row for _, rows in results for row in rows["baseline"]]
        sections = ["## Suite results", "\n".join(baseline_table(summarize(baseline))),
                    f"Check counts and median usage are pooled across all problems. {NOTES}"]
        for task, rows in results:
            sections += [problem_heading(task), problem_results(rows["baseline"], None, None, "###")]
    destination.write_text("\n\n".join(["# Harness Lab baseline measurement", "\n".join(context), *sections]) + "\n",
                           encoding="utf-8")


def write_report(destination, settings, change, results, records, *, suite):
    context = [f"- Codex `{settings['agent_version']}` with model `{settings['model']}`",
               f"- Reasoning effort `{settings['reasoning_effort']}` and timeout `{settings['timeout_seconds']} s`",
               f"- Attempt records `{records.name}`"]
    if change is None:
        write_baseline_report(destination, settings, context, results, suite)
        return None
    comparisons = [(task["name"], compare_results(rows["baseline"], rows["candidate"])) for task, rows in results]
    notes = f"{NOTES} Comparative metrics require matching trial coverage."
    if suite is None:
        (task, rows), = results
        comparison = comparisons[0][1]
        decision = comparison[3]
        context.insert(0, f"- Task `{task['name']}` (SHA-256 `{fingerprint(task['inputs'])}`)")
        sections = [problem_results(rows["baseline"], rows["candidate"], comparison, "##"), notes]
    else:
        work, perspective = suite
        context.insert(0, f"- Task `{work}` · Perspective `{perspective}` · "
                          f"{len(results)} problems, {settings['repeats']} repeats per arm per problem")
        baseline = [row for _, rows in results for row in rows["baseline"]]
        candidate = [row for _, rows in results for row in rows["candidate"]]
        before, after, _, _ = compare_results(baseline, candidate)
        metrics, _ = comparison_table(before, after, all(comparison[2] for _, comparison in comparisons))
        decision = suite_decision(comparisons)
        sections = ["## Suite results", "\n".join(metrics),
                    f"Check counts and median usage are pooled across all problems. {notes}"]
        for (task, rows), (_, comparison) in zip(results, comparisons):
            sections += [problem_heading(task), comparison[3],
                         problem_results(rows["baseline"], rows["candidate"], comparison, "###")]
    template = Template(Path(__file__).with_name("report-template.md").read_text(encoding="utf-8"))
    destination.write_text(template.substitute(context="\n".join(context), change=change, decision=decision,
                                               results="\n\n".join(sections)), encoding="utf-8")
    return decision


def write_attempt_records(destination, settings, change, results, attempts):
    records = {"schema": SCHEMA, "settings": settings,
               "task_fingerprints": {task["name"]: fingerprint(task["inputs"]) for task, _ in results},
               # Free-form error messages can include process output.
               "attempts": [{key: value for key, value in row.items() if key != "error"} for row in attempts]}
    if change is not None:
        records["change"] = change
    content = json.dumps(records, indent=2, sort_keys=True) + "\n"
    path = destination.with_name(destination.name + ".attempts.json")
    try:
        stream = path.open("x", encoding="utf-8")
    except FileExistsError:
        stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=destination.name + ".",
                                             suffix=".attempts.json", dir=destination.parent, delete=False)
    with stream:
        stream.write(content)
    return Path(stream.name)


def prepare_instructions(source, assets, binary, destination):
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise ValueError("Instruction replacement requires Linux bubblewrap for an attempt-local file mount")
    cwd = Path.cwd()
    project = next((path for path in (cwd, *cwd.parents) if (path / ".git").exists()), None)
    if project is None:
        raise ValueError("Run instruction replacement from the Git project whose AGENTS.md you want to test")
    target = project / "AGENTS.md"
    if target.is_symlink() or not target.is_file():
        raise ValueError(f"Instruction replacement needs a regular project file at {target}")
    if destination in (target, source):
        raise ValueError("--output must use a separate path from the instruction files")
    inputs = {"baseline": target.read_bytes(), "candidate": source.read_bytes()}
    commands = {}
    for arm, content in inputs.items():
        snapshot = assets / f"{arm}-AGENTS.md"
        snapshot.write_bytes(content)
        commands[arm] = [bwrap, "--die-with-parent", "--bind", "/", "/", "--dev-bind", "/dev", "/dev", "--ro-bind",
                         str(snapshot), str(target), "--", binary]
    # Check that the local file mounts work before starting any trials.
    subprocess.run(commands["candidate"][:-1] + ["true"], cwd=cwd, check=True, timeout=10)
    diff = unified_diff(inputs["baseline"].decode("utf-8", errors="replace").splitlines(keepends=True),
                        inputs["candidate"].decode("utf-8", errors="replace").splitlines(keepends=True),
                        fromfile="baseline/AGENTS.md", tofile="candidate/AGENTS.md")
    lines = ["Candidate replaces the project’s `AGENTS.md`.", ""]
    for line in diff:
        lines.append("    " + line.removesuffix("\n"))
        if not line.endswith("\n"):
            lines.append("    \\ No newline at end of file")
    if len(lines) == 2:
        lines.append("The two files have identical contents.")
    return commands, inputs, "\n".join(lines)


def run(tasks, settings, source, binary, python, runtime, destination, *, change_type, suite=None):
    if any(task["grading"]["mode"] != "data-only" for task in tasks) and not shutil.which("bwrap"):
        raise ValueError("This task's code verifier requires Linux bubblewrap. Use release-verification for data-only grading.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    overrides = ["-c", "model=" + json.dumps(settings["model"]),
                 "-c", "model_reasoning_effort=" + json.dumps(settings["reasoning_effort"])]
    with tempfile.TemporaryDirectory(prefix="harness-lab-inputs-") as assets, \
            tempfile.TemporaryDirectory(prefix=".harness-lab-eval-", dir=Path.cwd()) as trials:
        assets, trials = Path(assets), Path(trials)
        selected_instructions = {}
        change = change_record = None
        if source is None and change_type is None:
            commands = {"baseline": [binary]}
        elif change_type == "instructions":
            commands, selected_instructions, change = prepare_instructions(source, assets, binary, destination)
            change_record = {"type": change_type, "sha256": hashlib.sha256(selected_instructions["candidate"]).hexdigest()}
        elif change_type == "skill":
            commands = {"baseline": [binary], "candidate": [binary]}
            frozen_skill = assets / "skill" / source.name
            digest = fingerprint(copy_input(source, frozen_skill))
            change = f"Candidate adds skill `{source.name}` (SHA-256 `{digest}`)."
            change_record = {"type": change_type, "sha256": digest}
        else:
            raise ValueError(f"Unknown native change type: {change_type!r}")
        frozen_tasks = []
        for index, task in enumerate(tasks):
            task_assets = assets / f"problem-{index}"
            frozen_task = {**task, "workspace": task_assets / "workspace", "verifier": task_assets / "verifier"}
            for key in ("workspace", "verifier"):
                if copy_input(task[key], frozen_task[key]) != task["inputs"][key]:
                    raise ValueError(f"{task['name']} {key} changed while preparing the evaluation")
            if task.get("local_checks") is not None:
                frozen_checks = task_assets / "local_checks.py"
                shutil.copy2(task["local_checks"], frozen_checks)
                if hashlib.sha256(frozen_checks.read_bytes()).hexdigest() != task["inputs"]["local_checks_sha256"]:
                    raise ValueError(f"{task['name']} local checks changed while preparing the evaluation")
                frozen_task["local_checks"] = frozen_checks
            frozen_tasks.append((frozen_task, task_assets))
        results = []
        attempts = []
        arms = tuple(commands)
        repeats = settings["repeats"]
        for index, (task, task_assets) in enumerate(frozen_tasks):
            rows = {arm: [] for arm in arms}
            for repeat in range(1, repeats + 1):
                order = arms if (index * repeats + repeat) % 2 else reversed(arms)
                for arm in order:
                    name = f"trial-{repeat:03d}"
                    workspace = trials / f"problem-{index}-{arm}-{name}"
                    copy_input(task["workspace"], workspace)
                    if arm == "candidate" and change_type == "skill":
                        target = workspace / ".agents" / "skills" / source.name
                        if target.exists():
                            raise ValueError(f"Candidate skill already exists in the task workspace: {source.name}")
                        copy_input(frozen_skill, target)
                    print(f"{task['name']} · {arm}: trial {repeat}/{repeats}", flush=True)
                    observed = observe(commands[arm], workspace, overrides, selected_instructions.get(arm))
                    started = time.monotonic()
                    try:
                        row = execute(commands[arm], workspace, task["prompt"], overrides, settings["timeout_seconds"],
                                      task_assets / f"{arm}-{name}.jsonl")
                    except (OSError, ValueError, subprocess.SubprocessError) as error:
                        row = {"status": "error", "error": str(error)}
                    row.update(arm=arm, observed=observed)
                    row = score_trial(row, task, name, started, workspace, task_assets / f"{arm}-{name}",
                                      python, runtime, grade_native)
                    rows[arm].append(row)
                    attempts.append(row)
            results.append((task, rows))
        records = write_attempt_records(destination, settings, change_record, results, attempts)
        decision = write_report(destination, settings, change, results, records, suite=suite)
    print(f"Report: {destination}", flush=True)
    print(f"Attempt records: {records}", flush=True)
    if decision is not None:
        print(decision, flush=True)
    return 2 if any(row["status"] not in {"passed", "failed", "timeout"} for row in attempts) else 0
