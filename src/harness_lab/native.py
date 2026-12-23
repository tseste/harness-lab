"""Fresh Codex measurements with the user's normal profile and project context."""
from __future__ import annotations

import asyncio
from difflib import unified_diff
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
from string import Template
import subprocess
import tempfile
import time
import traceback
from uuid import uuid4

from . import __version__
from .evaluation import (GROUPS, SCHEMA, baseline_table, compare_results, comparison_table, copy_input,
                         correctness_changes, correctness_metrics, describe_correctness_changes, fingerprint,
                         freeze_task, grade, inventory, rate, record_attempt, score_trial, summarize, verifier_score)
from .execution import read_usage
from .exposure import (comparison_warning, observed_skill_changes, prompt_skill_paths, skill_exposure,
                       skill_identity, skill_name)
from .grading import GROUP_TIMEOUT_SECONDS
from .measurement import align_attempts, final_diff, snapshot
from .native_diagnostics import retain_evidence
from .native_isolation import NativeContext, copy_context, file_hash
from .reporting import build_report, public_attempt, render_measurements

OBSERVATIONS = ("Project instructions", "Prompt skills", "Discovered skills", "Hooks", "Local plugins")
NOTES = "Token totals use counts reported by Codex. Timeouts count as incomplete."


async def config_observations(codex, workspace, overrides, *, env=None):
    """Ask the installed Codex for its view of skills, hooks, and local plugins."""
    cwd = str(workspace)
    queries = {
        1: ("skills/list", {"cwds": [cwd]}),
        2: ("hooks/list", {"cwds": [cwd]}),
        3: ("plugin/list", {"cwds": [cwd], "marketplaceKinds": ["local"]}),
    }
    messages = [
        {"id": 0, "method": "initialize",
         "params": {"clientInfo": {"name": "harness_lab", "version": __version__},
                    "capabilities": {"experimentalApi": True}}},
        {"method": "initialized"},
        *({"id": key, "method": method, "params": params} for key, (method, params) in queries.items()),
    ]
    results = {}
    seen = set()
    try:
        process = await asyncio.create_subprocess_exec(
            *codex, "app-server", *overrides, cwd=workspace, env=env, stdin=asyncio.subprocess.PIPE,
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


def skill_description(skill):
    description = f"{skill['name']} ({skill['scope']}, {skill['path']})"
    if skill["sha256"]:
        description += f" (SHA-256 {skill['sha256']})"
    return description


def observe(codex, workspace, overrides, selected_instructions=None, *, env=None, source_path=None,
            candidate_skill=None):
    observed = dict.fromkeys(OBSERVATIONS)
    prompt = entries = None
    if selected_instructions is not None:
        observed["Selected AGENTS.md"] = None
    try:
        result = subprocess.run([*codex, "debug", "prompt-input", *overrides], cwd=workspace, env=env,
                                capture_output=True, timeout=8, check=True)
        messages = json.loads(result.stdout)
        if not isinstance(messages, list):
            raise ValueError("Invalid Codex prompt diagnostics")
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
        prompt = prompt_skill_paths(texts, workspace)
        observed["Prompt skills"] = tuple(sorted({name for name, _ in prompt}))
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        pass

    discovered = asyncio.run(config_observations(codex, workspace, overrides, env=env))
    data = discovered.get(1, {}).get("data")
    if isinstance(data, list) and data and all(
        isinstance(entry, dict) and isinstance(entry.get("skills"), list)
        and entry.get("cwd", str(workspace)) == str(workspace)
        and all(isinstance(skill, dict) and isinstance(skill.get("name"), str)
                and isinstance(skill.get("enabled"), bool) for skill in entry["skills"])
        for entry in data
    ):
        listed_skills = [skill for entry in data for skill in entry["skills"]]
        observed["Discovered skills"] = tuple(sorted({
            skill_description(skill_identity(skill, workspace, source_path))
            for skill in listed_skills
            if skill["enabled"] and all(isinstance(skill.get(key), str) and skill[key] for key in ("path", "scope"))
        }))
        if not any(entry.get("errors") for entry in data):
            entries = listed_skills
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
    exposure = None
    if candidate_skill is not None:
        exposure = skill_exposure(candidate_skill["name"], candidate_skill["sha256"], entries, prompt, workspace,
                                  source_path=source_path, expected_path=candidate_skill["expected_path"])
    return observed, exposure


def execute(codex, workspace, prompt, overrides, timeout, events, *, env=None):
    command = [*codex, "exec", "--ephemeral", "--json", "--color", "never", "--skip-git-repo-check",
               *overrides, "-"]
    with events.open("xb") as stdout, events.with_suffix(".stderr").open("xb") as stderr:
        started = time.monotonic()
        with subprocess.Popen(command, cwd=workspace, env=env, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr,
                              start_new_session=os.name != "nt") as process:
            try:
                process.communicate(prompt.encode(), timeout=timeout)
                stopped = time.monotonic()
                status = "completed" if process.returncode == 0 else "error"
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                stopped = time.monotonic()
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
    return {"status": status, "exit_code": process.returncode, "agent_seconds": stopped - started, **read_usage(events)}


def grade_native(workspace, verifier, output, python, runtime, *, mode, local_checks=None, groups=GROUPS):
    if mode != "data-only":
        return grade(workspace, verifier, output, python, runtime, mode=mode, local_checks=local_checks, groups=groups)
    # Data-only verifiers run as trusted tests with agent files excluded from imports.
    inventory(workspace)
    output.mkdir()
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    scores = {}
    for group in GROUPS:
        if group not in groups:
            scores[group] = {"passed": 0, "total": 0}
            continue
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
    arms = [("Baseline", baseline)]
    if candidate is not None:
        arms.append(("Candidate", candidate))
    categories = dict.fromkeys(key for _, rows in arms for row in rows for key in row.get("observed", {}))
    for label, rows in arms:
        lines += [f"{heading} {label}", ""]
        for key in categories:
            by_value = {}
            for row in rows:
                values = row.get("observed", {}).get(key)
                by_value.setdefault(tuple(values) if values is not None else None, []).append(row["trial"])
            for values, trials in by_value.items():
                shown = ", ".join(values) if values else ("Unavailable" if values is None else "None reported")
                lines.append(f"- **{key}** ({', '.join(trials)}) — {shown}")
        skill_visibility = {}
        for row in rows:
            if exposure := row.get("skill_exposure"):
                key = (exposure["name"], exposure["status"], exposure["invocation"])
                skill_visibility.setdefault(key, []).append(row["trial"])
        for (name, status, invocation), trials in skill_visibility.items():
            lines.append(f"- **Selected skill visibility** ({', '.join(trials)}) — "
                         f"`{name}` {status}. Invocation {invocation}.")
        lines.append("")
    if candidate is None:
        return "\n".join(lines)
    candidate = align_attempts(baseline, candidate)
    if candidate is None:
        return "\n".join(lines)
    lines += [f"{heading} Differences by trial pair", ""]
    comparable = False
    for before, after in zip(baseline, candidate):
        for key in categories:
            old, new = (row.get("observed", {}).get(key) for row in (before, after))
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
    if any("skill_exposure" in row for row in candidate):
        for row, change in zip(baseline, observed_skill_changes(baseline, candidate)):
            lines.append(f"- {row['trial']} · Observed skill change — {change}")
    return "\n".join(lines)


def problem_results(baseline, candidate, comparison, heading):
    if comparison is None:
        metrics = baseline_table(summarize(baseline))
    else:
        before, after, matched, _ = comparison
        metrics, _ = comparison_table(before, after, matched)
    return "\n".join([f"{heading} Results", "", *metrics, "",
                      f"{heading} Observed configuration", "",
                      "Codex startup diagnostics expose prompt skills and discoveries from its skill registry.", "",
                      observation_report(baseline, candidate, heading + "#")])


def suite_decision(comparisons, *, task_groups=None):
    regressed = []
    improved = []
    task_groups = task_groups or {}
    for name, (before, after, matched, _) in comparisons:
        omitted = set(GROUPS) - set(task_groups.get(name, GROUPS))
        metrics = [(key, label) for key, label in correctness_metrics(before, after) if key not in omitted]
        if not matched or any(key not in arm or rate(arm[key]) is None
                              for arm in (before, after) for key, _ in metrics):
            return "No suite decision. Every problem needs comparable correctness results."
        problem_regressed, problem_improved = correctness_changes(before, after, metrics)
        if problem_regressed:
            regressed.append(name)
        if problem_improved:
            improved.append(name)
    if regressed or improved:
        return describe_correctness_changes(regressed, improved)
    if all(rate(after["completion"]) == 1 for _, (_, after, _, _) in comparisons):
        return "Both setups completed every measured attempt."
    return "Correctness tied below full completion in the measured attempts."


def task_identity(task):
    if entry := task.get("index"):
        return (f"Benchmark `{entry['benchmark']}` · Release coverage `{entry['coverage']}` · "
                f"Revision `{entry['revision']}` · Original task `{entry['original_id']}` · Source `{entry['source']}`")
    return None


def problem_heading(task):
    provenance = task["provenance"]
    lines = [f"## {task['name']}", "", f"Task inputs SHA-256 `{fingerprint(task['inputs'])}`."]
    if provenance and all(provenance.get(key) for key in ("repository", "revision", "upstream_path")):
        url = f"{provenance['repository']}/tree/{provenance['revision']}/{provenance['upstream_path']}"
        lines[-1] += f" [Pinned upstream problem]({url})"
    if identity := task_identity(task):
        lines += ["", identity]
    return "\n".join(lines)


def selection_context(settings, results):
    plan = settings.get("selection")
    lines = []
    if len(results) == 1:
        (task, _), = results
        lines.append(f"- Task `{task['name']}` (SHA-256 `{fingerprint(task['inputs'])}`)")
        if identity := task_identity(task):
            lines.append(f"- {identity}")
    if plan:
        if len(results) > 1 and (benchmark := plan["benchmark"]):
            lines.append(f"- Benchmark `{benchmark}`")
        if tags := plan["perspectives"]:
            lines.append("- Perspectives " + ", ".join(f"`{tag}`" for tag in tags))
        if any(task.get("index") for task, _ in results):
            coverage = "subset" if plan["subset"] else "complete release"
            lines.append(f"- Coverage `{coverage}` · Problems `{len(results)}` · Distinct families `{plan['families']}`")
        lines.append(f"- Repeats per problem per arm `{plan['repeats']}` · Assigned attempts `{plan['attempts']}`")
    return lines


def suite_results(results, comparisons=None, *, notes=NOTES):
    groups = {}
    for index, (task, rows) in enumerate(results):
        entry = task.get("index") or {}
        key = (entry.get("benchmark"), entry.get("revision"), entry.get("scoring"))
        matched = comparisons is not None and comparisons[index][1][2]
        groups.setdefault(key, []).append((rows, matched))
    mixed = len(groups) > 1
    arms = ("baseline", "candidate") if comparisons is not None else ("baseline",)
    completions = ["| Source | " + " | ".join(arm.title() for arm in arms) + " |",
                   "| --- |" + " ---: |" * len(arms)]
    sections = []
    for (benchmark, _, scoring), problems in groups.items():
        rows_by_arm = {arm: [row for rows, _ in problems for row in rows[arm]] for arm in arms}
        baseline = summarize(rows_by_arm["baseline"])
        if comparisons is None:
            metrics = baseline_table(baseline)
        else:
            metrics, _ = comparison_table(baseline, summarize(rows_by_arm["candidate"]),
                                           all(matched for _, matched in problems))
        heading = f"## {benchmark} results" if mixed else "## Suite results"
        sections.append(heading)
        if scoring:
            sections.append(scoring)
        sections.append("\n".join(metrics))
        if mixed:
            counts = [f"{sum(row['status'] == 'passed' for row in rows)}/{len(rows)}"
                      for rows in rows_by_arm.values()]
            completions.append(f"| `{benchmark}` | " + " | ".join(counts) + " |")
    if mixed:
        return ["## Completion by source", "Verified completions out of assigned attempts.",
                "\n".join(completions), *sections, notes]
    return [*sections, f"Check counts and median usage are pooled across all problems. {notes}"]


def write_baseline_report(destination, measurements, context, results):
    if len(results) == 1:
        (_, rows), = results
        sections = [problem_results(rows["baseline"], None, None, "##"), NOTES]
    else:
        sections = suite_results(results)
        for task, rows in results:
            sections += [problem_heading(task), problem_results(rows["baseline"], None, None, "###")]
    destination.write_text("\n\n".join(["# Harness Lab baseline measurement", measurements, "## Provenance",
                                        "\n".join(context), *sections]) + "\n", encoding="utf-8")


def write_report(destination, settings, change, results, attempts, *, change_record, change_type):
    warnings = set()
    if change is not None:
        for _, rows in results:
            baseline, candidate = rows["baseline"], rows["candidate"]
            warning = comparison_warning(baseline, align_attempts(baseline, candidate) or candidate,
                                         change_type=change_type)
            if warning:
                warnings.add(warning)
    exploratory = bool(warnings)
    attempts = [public_attempt(row) for row in attempts]
    by_id = {row["attempt_id"]: row for row in attempts}
    results = [(task, {arm: [by_id[row["attempt_id"]] for row in rows] for arm, rows in arms.items()})
               for task, arms in results]
    comparisons = []
    if change is not None:
        for task, rows in results:
            before, after, matched, decision = compare_results(rows["baseline"], rows["candidate"])
            comparisons.append((task["name"], (before, after, matched and not exploratory, decision)))
    comparable = bool(comparisons) and all(comparison[2] for _, comparison in comparisons)
    task_perspectives = {task["name"]: (task.get("index") or {}).get("perspectives", ()) for task, _ in results}
    measurement = build_report(attempts, comparable=comparable, task_perspectives=task_perspectives)
    records = write_attempt_records(destination, settings, change_record, results, attempts, measurement)
    measurements = render_measurements(measurement, attempts)
    isolation = ", ".join(sorted({row["isolation"] for row in attempts}))
    context = [*selection_context(settings, results),
               f"- Codex `{settings['agent_version']}` with model `{settings['model']}`",
               f"- Reasoning effort `{settings['reasoning_effort']}` and timeout `{settings['timeout_seconds']} s`",
               f"- Profile `{settings['profile']}` · Attempt isolation `{isolation}`",
               f"- Attempt records `{records.name}`",
               *(f"- {warning}" for warning in settings.get("profile_warnings", ()))]
    if change is None:
        if isolation != "verified":
            context.append("- Exploratory measurement")
        write_baseline_report(destination, measurements, context, results)
        return None, records
    notes = NOTES if exploratory else f"{NOTES} Comparative metrics require matching trial coverage."
    if len(results) == 1:
        (_, rows), = results
        comparison = comparisons[0][1]
        decision = comparison[3]
        sections = [problem_results(rows["baseline"], rows["candidate"], comparison, "##"), notes]
    else:
        task_groups = {task["name"]: task["grading"].get("groups", GROUPS) for task, _ in results}
        decision = suite_decision(comparisons, task_groups=task_groups)
        sections = suite_results(results, comparisons, notes=notes)
        for (task, rows), (_, comparison) in zip(results, comparisons):
            sections.append(problem_heading(task))
            if not exploratory:
                sections.append(comparison[3])
            sections.append(problem_results(rows["baseline"], rows["candidate"], comparison, "###"))
    if exploratory:
        decision = "Exploratory measurement. " + " ".join(sorted(warnings))
    template = Template(Path(__file__).with_name("report-template.md").read_text(encoding="utf-8"))
    destination.write_text(template.substitute(measurements=measurements, context="\n".join(context),
                                               change=change, decision=decision,
                                               results="\n\n".join(sections)), encoding="utf-8")
    return decision, records


def write_attempt_records(destination, settings, change, results, attempts, measurement):
    records = {"schema": SCHEMA, "settings": settings,
               "task_fingerprints": {task["name"]: fingerprint(task["inputs"]) for task, _ in results},
               "measurement": measurement, "attempts": attempts}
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


def prepare_instructions(source, assets, context, destination):
    if not context.bwrap:
        raise ValueError("Instruction replacement requires Linux bubblewrap for an attempt-local file mount")
    if not context.everyday:
        raise ValueError("Instruction replacement requires the everyday profile")
    if context.project is None:
        raise ValueError("Run instruction replacement from the Git project whose AGENTS.md you want to test")
    target = context.project / "AGENTS.md"
    baseline = context.project_mounts.get(target)
    if baseline is None:
        raise ValueError(f"Instruction replacement needs a regular project file at {target}")
    if destination in (target, source):
        raise ValueError("--output must use a separate path from the instruction files")
    snapshot = assets / "candidate-AGENTS.md"
    copy_context(source, snapshot)
    inputs = {"baseline": baseline.read_bytes(), "candidate": snapshot.read_bytes()}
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
    return (target, snapshot, hashlib.sha256(inputs["candidate"]).hexdigest()), inputs, "\n".join(lines)


def run(tasks, settings, source, binary, python, runtime, destination, *, change_type):
    if any(task["grading"]["mode"] != "data-only" for task in tasks) and not shutil.which("bwrap"):
        raise ValueError("This task's code verifier requires Linux bubblewrap. Use release-verification for data-only grading.")
    driver = Path(__file__)
    settings["grader_identity"] = {**{key: runtime[key] for key in ("python_sha256", "python_version", "packages", "pytest")},
                                   "driver_sha256": file_hash(driver),
                                   "evaluation_sha256": file_hash(driver.with_name("evaluation.py")),
                                   "grading_sha256": file_hash(driver.with_name("grading.py"))}
    settings["execution_sha256"] = fingerprint({name: file_hash(driver.with_name(name))
                                                for name in ("execution.py", "native_isolation.py",
                                                             "native_diagnostics.py", "exposure.py",
                                                             "measurement.py", "codex_telemetry.py")})
    destination.parent.mkdir(parents=True, exist_ok=True)
    overrides = ["-c", "model=" + json.dumps(settings["model"]),
                 "-c", "model_reasoning_effort=" + json.dumps(settings["reasoning_effort"])]
    run_id = uuid4().hex
    with tempfile.TemporaryDirectory(prefix="harness-lab-inputs-") as assets, \
            tempfile.TemporaryDirectory(prefix=".harness-lab-eval-", dir=Path.cwd()) as trials:
        assets, trials = Path(assets).resolve(), Path(trials).resolve()
        context = NativeContext(assets, binary, settings, verifiers=(task["verifier"] for task in tasks))
        selected_instructions = {}
        change = change_record = None
        replacement = None
        if change_type == "instructions":
            replacement, selected_instructions, change = prepare_instructions(source, assets, context, destination)
            change_record = {"type": change_type, "sha256": replacement[2]}
        elif change_type == "skill":
            frozen_skill = assets / "skill" / source.name
            skill_inventory = copy_input(source, frozen_skill)
            digest = fingerprint(skill_inventory)
            declared_skill = frozen_skill / "SKILL.md"
            exposed_name = skill_name(declared_skill)
            exposed_digest = file_hash(declared_skill)
            change = f"Candidate adds skill `{source.name}` (SHA-256 `{digest}`)."
            change_record = {"type": change_type, "sha256": digest}
        elif source is not None or change_type is not None:
            raise ValueError(f"Unknown native change type: {change_type!r}")
        frozen_tasks = []
        for index, task in enumerate(tasks):
            task_assets = assets / f"problem-{index}"
            frozen_tasks.append((freeze_task(task, task_assets), task_assets))
        results = []
        attempts = []
        failures = []
        arms = ("baseline", "candidate") if change_type else ("baseline",)
        repeats = settings["repeats"]
        for index, (task, task_assets) in enumerate(frozen_tasks):
            rows = {arm: [] for arm in arms}
            for repeat in range(1, repeats + 1):
                order = arms if (index * repeats + repeat) % 2 else reversed(arms)
                for arm in order:
                    name = f"trial-{repeat:03d}"
                    attempt = f"problem-{index}-{arm}-{name}"
                    state = assets / attempt
                    events = task_assets / f"{arm}-{name}.jsonl"
                    grading = task_assets / f"{arm}-{name}"
                    print(f"{task['name']} · {arm}: trial {repeat}/{repeats}", flush=True)
                    workspace = trials / attempt
                    observed, exposure = dict.fromkeys(OBSERVATIONS), None
                    if arm in selected_instructions:
                        observed["Selected AGENTS.md"] = None
                    before = setup_sha256 = setup_seconds = None
                    started = time.monotonic()
                    try:
                        workspace = context.workspace(state, workspace)
                        declared = copy_input(task["workspace"], workspace, expected=task["inputs"]["workspace"])
                        candidate_skill = None
                        if change_type == "skill":
                            target = None
                            if arm == "candidate":
                                target = workspace / ".agents" / "skills" / source.name
                                if target.exists():
                                    raise ValueError("Candidate skill already exists in the task workspace")
                                copy_input(frozen_skill, target, expected=skill_inventory)
                                declared = inventory(workspace)
                            candidate_skill = {"name": exposed_name, "sha256": exposed_digest if target else None,
                                               "expected_path": target / "SKILL.md" if target else None}
                        selected_replacement = replacement if arm == "candidate" else None
                        command, env, source_path = context.attempt(state, workspace, selected_replacement)
                        observed, exposure = observe(command, workspace, overrides, selected_instructions.get(arm),
                                                     env=env, source_path=source_path, candidate_skill=candidate_skill)
                        instruction_digest = (hashlib.sha256(selected_instructions[arm]).hexdigest()
                                              if arm in selected_instructions else None)
                        setup_sha256 = fingerprint({"context_sha256": settings["context_sha256"],
                                                    "workspace": declared, "profile": settings["profile"],
                                                    "instructions_sha256": instruction_digest})
                        before = snapshot(workspace)
                        setup_seconds = time.monotonic() - started
                        row = execute(command, workspace, task["prompt"], overrides, settings["timeout_seconds"],
                                      events, env=env)
                    except (OSError, ValueError, subprocess.SubprocessError):
                        row = {"status": "setup_error" if setup_seconds is None else "error",
                               "error": traceback.format_exc()}
                        if setup_seconds is None:
                            setup_seconds = time.monotonic() - started
                    row.update(final_diff(before, workspace))
                    isolation = "exploratory" if row["status"] == "setup_error" else context.isolation
                    row.update(arm=arm, observed=observed, profile=settings["profile"], isolation=isolation)
                    if exposure is not None:
                        row["skill_exposure"] = exposure
                    row = score_trial(row, task, name, started, workspace, grading, python, runtime, grade_native)
                    record_attempt(row, run_id, attempt, setup_sha256, setup_seconds)
                    rows[arm].append(row)
                    attempts.append(row)
                    if row["status"] != "passed":
                        failures.append((attempt, row, events, grading))
            results.append((task, rows))
        evidence, incomplete_evidence = retain_evidence(run_id, failures)
        decision, records = write_report(destination, settings, change, results, attempts,
                                         change_record=change_record, change_type=change_type)
    print(f"Report: {destination}", flush=True)
    print(f"Attempt records: {records}", flush=True)
    if evidence is not None:
        print(f"Private failure evidence: {evidence}", flush=True)
    if incomplete_evidence:
        print("Some failure evidence could not be saved to ~/.local/state/harness-lab/evidence.", flush=True)
    if decision is not None:
        print(decision, flush=True)
    return 2 if any(row["status"] not in {"passed", "failed", "timeout"} for row in attempts) else 0
