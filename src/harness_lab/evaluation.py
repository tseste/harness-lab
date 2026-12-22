"""Measure a Codex baseline or compare it with a supplied change."""
from __future__ import annotations

import argparse
import ast
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from itertools import zip_longest
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from .exposure import comparison_warning, observed_skill_changes, skill_name
from .grading import GROUP_TIMEOUT_SECONDS, ORACLE_APIS, TRUSTED_OVERHEAD_SECONDS
from .setup_layout import PROJECT_LAYOUT

SCHEMA = 1
GROUPS = ("f2p", "p2p")
PERFORMANCE_METRICS = (
    ("agent_seconds", "agent time (s)"), ("trial_seconds", "end-to-end time (s)"),
    ("tokens", "total tokens"), ("input_tokens", "input tokens"),
    ("cached_input_tokens", "cached input tokens"), ("output_tokens", "output tokens"),
    ("cost_usd", "cost (USD)"),
)
LOCAL_CHECKS = {
    "serving-rpc-v1": Path(__file__).with_name("local_checks") / "serving.py",
    "feature-parity-rpc-v1": Path(__file__).with_name("local_checks") / "feature_parity.py",
    "monitoring-rpc-v1": Path(__file__).with_name("local_checks") / "monitoring_regression.py",
}
IDENTITY_KEYS = ("harness", "model", "reasoning_effort", "backend", "profile", "repeats", "timeout_seconds", "agent_version",
                 "agent_binary_sha256", "inference_identity", "grader_identity", "execution_sha256")
SOURCE_DATA = Path(__file__).resolve().parents[2] / "benchmarks"
DATA = SOURCE_DATA if SOURCE_DATA.is_dir() else Path(__file__).parent / "data" / "benchmarks"
NAMED_TASKS = {"api-pagination", "checkout-incident", "feature-parity", "monitoring-regression",
               "network-segmentation", "release-verification", "serving", "training-data-quality"}
SUITES = {("implement", "ml"): ("serving", "feature-parity", "monitoring-regression")}
IGNORED = {"__pycache__", ".pytest_cache", ".git"}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def inventory(directory: Path):
    """Reject links before copying: declared inputs must not escape their tree."""
    files = []
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if any(part in IGNORED for part in relative.parts):
            continue
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"Input contains a link or special file: {path}")
        if path.is_file():
            files.append({"path": relative.as_posix(),
                          "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                          "mode": path.stat().st_mode & 0o777})
    return files


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def copy_input(source: Path, destination: Path, *, expected=None):
    observed = inventory(source)
    if expected is not None and observed != expected:
        raise ValueError(f"Declared input changed: {source}")
    expected = observed
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns(*IGNORED))
    if inventory(destination) != expected:
        raise ValueError(f"Input changed while copying: {source}")
    return expected


def task_source(value: str):
    named_task = value in NAMED_TASKS
    source = DATA / value if named_task else Path(value).expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"Unknown task or missing task directory: {value}")
    # Built-in Oracle inputs retain their original upstream layout and bytes.
    builtin = (source / "problem.json").is_file() and (source / "repo").is_dir()
    workspace = source / ("repo" if builtin else "workspace")
    verifier = source / ("tests" if builtin else "verifier")
    if not workspace.is_dir() or not all((verifier / f"test_{g}.py").is_file() for g in GROUPS):
        raise ValueError("A task needs workspace/ and verifier/test_f2p.py + test_p2p.py")
    if builtin:
        prompt = "Implement this specification in the current repository.\n\n```json\n" + json.dumps(
            read_json(source / "problem.json")["problem"], indent=2) + "\n```\n"
    else:
        prompt = (source / "prompt.md").read_text(encoding="utf-8")
    grading = read_json(source / "grading.json") if (source / "grading.json").is_file() else {"mode": "pytest"}
    modes = ("pytest", "data-only", *ORACLE_APIS)
    if grading not in ({"mode": mode} for mode in modes):
        raise ValueError("grading.json must select one of these modes: " + ", ".join(modes))
    inputs = {"prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
              "workspace": inventory(workspace), "verifier": inventory(verifier), "grading": grading}
    local_checks = LOCAL_CHECKS.get(grading["mode"])
    if local_checks is not None:
        inputs["local_checks_sha256"] = hashlib.sha256(local_checks.read_bytes()).hexdigest()
    provenance = read_json(source / "provenance.json") if (source / "provenance.json").is_file() else None
    if builtin and provenance:
        for entry in provenance["files"]:
            if hashlib.sha256((source / entry["path"]).read_bytes()).hexdigest() != entry["sha256"]:
                raise ValueError(f"Pinned benchmark file changed: {entry['path']}")
    return {"name": value if named_task else source.name, "source": source,
            "workspace": workspace, "verifier": verifier, "prompt": prompt,
            "inputs": inputs, "provenance": provenance, "grading": grading,
            "local_checks": local_checks}


def freeze_task(task, destination: Path, *, preserve_source=False):
    if preserve_source:
        # Preserve the endpoint artifact layout and upstream benchmark provenance.
        copy_input(task["source"], destination)
        frozen = task_source(str(destination))
        if frozen["inputs"] != task["inputs"] or frozen["provenance"] != task["provenance"]:
            raise ValueError("Declared task inputs changed while freezing the task")
        workspace, verifier = frozen["workspace"], frozen["verifier"]
    else:
        workspace, verifier = destination / "workspace", destination / "verifier"
        copy_input(task["workspace"], workspace, expected=task["inputs"]["workspace"])
        copy_input(task["verifier"], verifier, expected=task["inputs"]["verifier"])
    local_checks = None
    if task["local_checks"] is not None:
        if preserve_source:
            local_checks = destination.parent / "local_checks.py"
        else:
            local_checks = destination / "local_checks.py"
        shutil.copy2(task["local_checks"], local_checks)
        if hashlib.sha256(local_checks.read_bytes()).hexdigest() != task["inputs"]["local_checks_sha256"]:
            raise ValueError("Local checks changed while freezing the task")
    return {**task, "workspace": workspace, "verifier": verifier, "local_checks": local_checks}


def materialize_trial(trial: Path, task, harness: str, skill: Path | None,
                      inherited_setup: Path | None = None, published_setup=None, *,
                      skill_inputs=None, setup_inputs=None):
    """The setup call is shared with `harness-lab setup`, including release pins."""
    from .setup import _safe_destination, apply_setup
    trial.mkdir(parents=True)
    workspace, profile = trial / "workspace", trial / "profile"
    copy_input(task["workspace"], workspace, expected=task["inputs"]["workspace"])
    profile.mkdir()
    if inherited_setup:
        # A saved measured setup can include previously accepted candidate skills.
        # Restore its frozen bytes instead of applying today's published release.
        overlay = inventory(inherited_setup)
        if setup_inputs is not None and overlay != setup_inputs:
            raise ValueError("Inherited setup changed after it was selected")
        for entry in overlay:
            target = workspace / entry["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(inherited_setup / entry["path"], target)
        published = published_setup
    else:
        published = apply_setup(workspace, harness)
    if skill:
        relative = Path(published["skill_directory"]) / skill.name / "SKILL.md"
        target = _safe_destination(workspace, relative.as_posix()).parent
        if target.exists():
            raise ValueError(f"Candidate replaces a published skill: {skill.name}")
        copy_input(skill, target, expected=skill_inputs)
    declared = inventory(workspace)
    if inherited_setup:
        by_path = {entry["path"]: entry for entry in declared}
        if any(by_path.get(entry["path"]) != entry for entry in overlay):
            raise ValueError("Inherited setup changed while copying")
    write_json(trial / "inputs.json", {"published_setup": published, "workspace": declared,
                                       "profile": inventory(profile)})
    return workspace, profile, published


def grader_runtime(python: Path):
    result = subprocess.run([str(python), "-I", "-c", "import json,sys,sysconfig,pytest,importlib.metadata as m; print(json.dumps({"
                             "'prefix':sys.prefix,'base_prefix':sys.base_prefix,'pytest':pytest.__version__,"
                             "'base_executable':sys._base_executable,'purelib':sysconfig.get_path('purelib'),"
                             "'python_version':sys.version,'packages':{n:m.version(n) for n in "
                             "['pytest','iniconfig','packaging','pluggy','pygments']}}))"],
                            capture_output=True, text=True, check=True)
    runtime = json.loads(result.stdout)
    if runtime["pytest"] != "9.1.0":
        raise ValueError(f"Verifier requires pytest==9.1.0; found {runtime['pytest']}")
    runtime["python_sha256"] = hashlib.sha256(Path(runtime["base_executable"]).resolve().read_bytes()).hexdigest()
    return runtime


def verifier_score(group, test_file, report, returncode, log):
    if returncode not in (0, 1) or not report.is_file():
        raise ValueError(f"Verifier {group} failed (exit {returncode}); see {log}")
    cases = ET.parse(report).getroot().findall(".//testcase")
    # A collection failure or skipped test cannot manufacture a complete pass.
    module = ast.parse(test_file.read_text(encoding="utf-8"))
    expected = sum(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
                   for n in module.body)
    if not cases or len(cases) < expected:
        raise ValueError(f"Verifier {group} did not collect every declared test")
    passed = sum(not any(c.find(t) is not None for t in ("failure", "error", "skipped")) for c in cases)
    return {"passed": passed, "total": len(cases)}


def grade(workspace: Path, verifier: Path, output: Path, python: Path, runtime, *, mode="pytest",
          local_checks: Path | None = None):
    """Run the frozen verifier only after the agent has exited, without networking."""
    from .execution import sandbox_command
    output.mkdir()
    profile = output / "profile"
    profile.mkdir()
    trusted_workspace = output / "trusted-workspace"
    trusted_workspace.mkdir()
    # Mount at fixed trusted paths, never beneath the writable agent workspace.
    mounts = {"/tests": verifier, "/opt/harness-python": Path(runtime["base_prefix"]),
              "/opt/harness-grader": Path(runtime["prefix"]),
              "/driver/grading.py": Path(__file__).with_name("grading.py")}
    checks = [(group, verifier / f"test_{group}.py", f"/tests/test_{group}.py") for group in GROUPS]
    if local_checks is None:
        local_checks = LOCAL_CHECKS.get(mode)
    if local_checks is not None:
        if mode not in ORACLE_APIS:
            raise ValueError("Local checks require isolated Oracle grading")
        mounts["/local-checks/test_local.py"] = local_checks
        checks.append(("local", local_checks, "/local-checks/test_local.py"))
    executable = Path(runtime["base_executable"]).resolve().relative_to(Path(runtime["base_prefix"]).resolve())
    purelib = Path(runtime["purelib"]).relative_to(Path(runtime["prefix"]))
    # Code tasks expose the submission only to the separate application jail.
    # Other modes retain a read-only data workspace for normal Path-based checks.
    if mode in ORACLE_APIS:
        mounts["/submission"] = workspace
    elif mode == "data-only":
        mounts["/workspace"] = workspace
    prefix = sandbox_command(workspace=workspace if mode == "pytest" else trusted_workspace, profile=profile,
                             readonly_mounts=mounts, writable_mounts={"/logs": output})
    prefix += ["--ro-bind", prefix[0], "/driver/bwrap"]
    scores = {}
    for group, test_file, mounted_test in checks:
        report = output / f"{group}.xml"
        command = [*prefix, str(Path("/opt/harness-python") / executable), "-I", "-S",
                   "/driver/grading.py", "verify", mode, f"/opt/harness-grader/{purelib.as_posix()}",
                   "-q", "-p", "no:cacheprovider", f"--confcutdir={Path(mounted_test).parent}", "-c", "/dev/null",
                   mounted_test, f"--junitxml=/logs/{group}.xml"]
        log_path = output / f"{group}.log"
        with log_path.open("w") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=GROUP_TIMEOUT_SECONDS + (TRUSTED_OVERHEAD_SECONDS
                                                                  if mode in ORACLE_APIS else 0))
        scores[group] = verifier_score(group, test_file, report, result.returncode, log_path)
    return scores


def score_trial(row, task, trial, started, workspace, output, python, runtime, grader):
    row.update(task=task["name"], trial=trial, tests=None, execution_status=row["status"])
    if row["status"] in {"completed", "timeout"}:
        try:
            if inventory(task["verifier"]) != task["inputs"]["verifier"]:
                raise ValueError("Verifier changed after the task was loaded")
            options = {}
            local_checks = task.get("local_checks")
            if local_checks is not None:
                if hashlib.sha256(local_checks.read_bytes()).hexdigest() != task["inputs"]["local_checks_sha256"]:
                    raise ValueError("Local checks changed after the task was loaded")
                options["local_checks"] = local_checks
            row["tests"] = grader(workspace, task["verifier"], output, python, runtime,
                                  mode=task["grading"]["mode"], **options)
            if row["execution_status"] == "completed":
                row["status"] = "passed" if all(s["passed"] == s["total"] for s in row["tests"].values()) else "failed"
        except (OSError, ValueError, subprocess.SubprocessError, ET.ParseError) as error:
            row.update(status="grader_error", error=str(error))
    row["trial_seconds"] = time.monotonic() - started
    # Missing usage stays null; absent provider pricing is never guessed.
    for key in ("agent_seconds", "input_tokens", "cached_input_tokens", "output_tokens", "cost_usd"):
        row.setdefault(key, None)
    row["tokens"] = (row["input_tokens"] + row["output_tokens"]
                     if row["input_tokens"] is not None and row["output_tokens"] is not None else None)
    return row


def endpoint_skill_exposure(row, metadata, selection, *, candidate=False):
    name, expected_digest = selection
    result = {"name": name, "status": "unknown", "matches": [], "invocation": "unknown"}
    catalog = row.get("prompt_skills")
    if catalog is None:
        return result
    sandbox_workspace = Path("/workspace")
    files = {entry["path"]: entry["sha256"] for entry in (
        metadata["task_inputs"]["workspace"] + metadata["setup"]["files"])}
    matches = result["matches"]
    for entry in catalog:
        if entry["name"] != name:
            continue
        path = Path(entry["path"]) if entry["path"] is not None else None
        relative = (path.relative_to(sandbox_workspace).as_posix()
                    if path is not None and path.is_relative_to(sandbox_workspace) else None)
        matches.append({"name": name, "path": f"./{relative}" if relative is not None else entry["path"],
                        "scope": "workspace" if relative is not None else "unknown", "sha256": files.get(relative)})
    if len(matches) > 1:
        result["status"] = "duplicate"
    elif not matches:
        result["status"] = "missing"
    elif matches[0]["sha256"] is not None:
        expected_path = ("./" + (Path(metadata["published_setup"]["skill_directory"])
                                 / metadata["candidate"]["name"] / "SKILL.md").as_posix() if candidate else None)
        matches_candidate = (matches[0]["path"] == expected_path and matches[0]["sha256"] == expected_digest)
        result["status"] = "available" if not candidate or matches_candidate else "mismatch"
    return result


def prepare_endpoint_arm(arm, task, settings, skill, python, runtime, *, selection=None, skill_inputs=None):
    from .execution import execute_trial
    from .setup import _safe_destination

    arm.mkdir(parents=True)
    rows = []
    metadata = {"schema": SCHEMA, "settings": settings, "task": task["name"],
                "task_inputs": task["inputs"], "benchmark": task["provenance"],
                "candidate": {"name": skill.name, "files": skill_inputs,
                              "skill_name": selection[0], "skill_sha256": selection[1]} if skill else None,
                "created_at": datetime.now(timezone.utc).isoformat()}
    write_json(arm / "run.json", metadata)
    original = {entry["path"]: entry for entry in task["inputs"]["workspace"]}

    def attempt(repeat, *, inherited_setup=None, published_setup=None, setup_inputs=None, sequence=None):
        if inherited_setup is None and skill is None and "setup" in metadata:
            inherited_setup = arm / "setup"
            published_setup = metadata["published_setup"]
            setup_inputs = metadata["setup"]["files"]
        trial = arm / f"trial-{repeat + 1:03d}"
        workspace, profile, setup = materialize_trial(trial, task, settings["harness"], skill,
                                                     inherited_setup, published_setup,
                                                     skill_inputs=skill_inputs, setup_inputs=setup_inputs)
        declared = inventory(workspace)
        overlay = [entry for entry in declared if original.get(entry["path"]) != entry]
        if "setup" not in metadata:
            frozen = arm / "setup"
            frozen.mkdir()
            for entry in overlay:
                target = frozen / entry["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(workspace / entry["path"], target)
            if inventory(frozen) != overlay:
                raise ValueError("Setup changed while freezing the measured arm")
            metadata["setup"] = {"files": overlay, "sha256": fingerprint(overlay)}
            metadata["declared_skills"] = [entry for entry in declared
                                           if "/skills/" in entry["path"] and entry["path"].endswith("/SKILL.md")]
        elif metadata["setup"]["files"] != overlay or metadata["published_setup"] != setup:
            raise ValueError("Setup changed between trials. Frozen measured arms require identical inputs")
        metadata["published_setup"] = setup
        write_json(arm / "run.json", metadata)
        started = time.monotonic()
        print(f"{arm.name}: trial {repeat + 1}/{settings['repeats']}", flush=True)
        try:
            codex_config = PROJECT_LAYOUT["codex"][1]
            developer_instructions = None
            if settings["harness"] == "codex" and setup and setup.get("instructions") == codex_config:
                # The isolated CLI does not load project config for an untrusted workspace.
                config = _safe_destination(workspace, codex_config)
                with config.open("rb") as stream:
                    developer_instructions = tomllib.load(stream).get("developer_instructions")
                if not isinstance(developer_instructions, str):
                    raise ValueError(f"Published Codex developer instructions are missing from {codex_config}.")
            row = execute_trial(workspace=workspace, prompt=task["prompt"], profile=profile,
                                output=trial / "agent", settings=deepcopy(settings),
                                developer_instructions=developer_instructions)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            row = {"status": "error", "error": str(error)}
        row.setdefault("profile", settings.get("profile", "clean"))
        row.setdefault("isolation", "exploratory")
        if sequence is not None:
            row["sequence"] = sequence
        if selection is not None:
            row["skill_exposure"] = endpoint_skill_exposure(row, metadata, selection, candidate=skill is not None)
        score_trial(row, task, trial.name, started, workspace, trial / "verifier", python, runtime, grade)
        try:
            row["artifacts"] = inventory(trial / "agent") if (trial / "agent").is_dir() else []
            row["final_workspace"] = inventory(workspace)
        except ValueError as error:
            row.update(status="artifact_error", error=str(error))
        write_json(trial / "result.json", row)
        rows.append(row)
        write_json(arm / "results.json", rows)

    return metadata, rows, attempt


def execute_arm(arm: Path, task, settings, skill, python, runtime,
                inherited_setup: Path | None = None, published_setup=None):
    settings = {"profile": "clean", **settings}
    skill_inputs = inventory(skill) if skill is not None else None
    selection = endpoint_skill_selection(skill, skill_inputs) if skill is not None else None
    setup_inputs = inventory(inherited_setup) if inherited_setup is not None else None
    metadata, rows, attempt = prepare_endpoint_arm(arm, task, settings, skill, python, runtime,
                                                   selection=selection, skill_inputs=skill_inputs)
    for repeat in range(settings["repeats"]):
        attempt(repeat, inherited_setup=inherited_setup, published_setup=published_setup, setup_inputs=setup_inputs)
    return metadata, rows


def endpoint_skill_selection(skill, skill_inputs):
    digest = next((entry["sha256"] for entry in skill_inputs if entry["path"] == "SKILL.md"), None)
    if digest is None:
        raise ValueError(f"Declared skill is missing SKILL.md: {skill}")
    return skill_name(skill / "SKILL.md"), digest


def execute_comparison(run, task, settings, skill, skill_inputs, python, runtime, saved):
    selection = endpoint_skill_selection(skill, skill_inputs)
    candidate_meta, candidate_rows, candidate_attempt = prepare_endpoint_arm(
        run / "candidate", task, settings, skill, python, runtime, selection=selection, skill_inputs=skill_inputs)
    if saved:
        base, baseline_meta, baseline_rows = saved
        baseline_rows = [{**row, "skill_exposure": endpoint_skill_exposure(row, baseline_meta, selection)}
                         for row in baseline_rows]
    else:
        base = run / "baseline"
        baseline_meta, baseline_rows, baseline_attempt = prepare_endpoint_arm(
            base, task, settings, None, python, runtime, selection=selection)

    def attempt_candidate(repeat, sequence):
        candidate_attempt(repeat, inherited_setup=base / "setup", published_setup=baseline_meta["published_setup"],
                          setup_inputs=baseline_meta["setup"]["files"], sequence=sequence)

    for repeat in range(settings["repeats"]):
        if saved:
            attempt_candidate(repeat, repeat + 1)
        elif repeat % 2 == 0:
            baseline_attempt(repeat, sequence=2 * repeat + 1)
            attempt_candidate(repeat, 2 * repeat + 2)
        else:
            attempt_candidate(repeat, 2 * repeat + 1)
            baseline_attempt(repeat, sequence=2 * repeat + 2)
    render_report(run, base, baseline_meta, baseline_rows, candidate_meta, candidate_rows)
    return baseline_rows + candidate_rows


def load_baseline(path: Path, task, settings):
    # A comparison directory denotes its measured candidate; an arm denotes itself.
    if (path / "candidate" / "run.json").is_file():
        path = path / "candidate"
    metadata, rows = read_json(path / "run.json"), read_json(path / "results.json")
    if metadata.get("schema") != SCHEMA or metadata.get("task_inputs") != task["inputs"]:
        raise ValueError("Saved baseline has different task/verifier inputs or report schema")
    for key in IDENTITY_KEYS:
        if key not in metadata["settings"] or key not in settings:
            raise ValueError(f"Saved baseline setting missing: {key}")
        if metadata["settings"].get(key) != settings.get(key):
            raise ValueError(f"Saved baseline setting differs: {key}")
    if (len(rows) != metadata["settings"]["repeats"] or not rows
            or any(row["status"] not in {"passed", "failed", "timeout"} for row in rows)):
        raise ValueError("Saved baseline must contain measured trials without infrastructure failures")
    if not metadata.get("setup") or not (path / "setup").is_dir():
        raise ValueError("Saved baseline has no frozen setup overlay; preserve this evidence and measure a fresh arm")
    if (inventory(path / "setup") != metadata["setup"]["files"]
            or fingerprint(metadata["setup"]["files"]) != metadata["setup"]["sha256"]):
        raise ValueError("Saved baseline setup bytes do not match their recorded hashes")
    return path, metadata, rows


def summarize(rows):
    scored = [r for r in rows if r["status"] in {"passed", "failed", "timeout"}]
    result = {"completion": {"passed": sum(r["status"] == "passed" for r in scored), "total": len(scored)},
              "infrastructure_failures": len(rows) - len(scored)}
    for group in GROUPS:
        result[group] = {"passed": sum(r["tests"][group]["passed"] for r in rows if r["tests"]),
                         "total": sum(r["tests"][group]["total"] for r in rows if r["tests"])}
    local = [r["tests"]["local"] for r in rows if r["tests"] and "local" in r["tests"]]
    if local:
        result["local"] = {"passed": sum(score["passed"] for score in local),
                           "total": sum(score["total"] for score in local)}
        result["local_coverage"] = sum(score["total"] > 0 for score in local)
    for key, _ in PERFORMANCE_METRICS:
        values = [r[key] for r in scored if r.get(key) is not None]
        result[key] = {"median": median(values) if values else None, "n": len(values)}
    return result


def rate(value):
    return value["passed"] / value["total"] if value["total"] else None


def correctness_metrics(*summaries):
    metrics = (("completion", "task completion"), ("f2p", "new behavior (F2P)"),
               ("p2p", "existing behavior (P2P)"))
    if any("local" in summary for summary in summaries):
        metrics += (("local", "local checks"),)
    return metrics


def compare_results(before, after):
    a, b = summarize(before), summarize(after)
    complete = not a["infrastructure_failures"] and not b["infrastructure_failures"]
    matching_trials = len(before) == len(after)
    matching_local = True
    if "local" in a or "local" in b:
        def local_totals(rows):
            return [(row["tests"] or {}).get("local", {}).get("total", 0) for row in rows]

        before_totals = local_totals(before)
        matching_local = all(before_totals) and before_totals == local_totals(after)
    matched = complete and matching_trials and matching_local
    ar, br = rate(a["completion"]), rate(b["completion"])
    correctness = correctness_metrics(a, b)
    available = all(key in summary and rate(summary[key]) is not None
                    for summary in (a, b) for key, _ in correctness)
    regressed = [label for key, label in correctness
                 if available and rate(b[key]) < rate(a[key])]
    improved = [label for key, label in correctness
                if available and rate(b[key]) > rate(a[key])]
    # Comparable coverage comes first; no correctness gain cancels a regression.
    if not complete:
        decision = "No decision: resolve execution or verifier failures and rerun."
    elif not matching_trials:
        decision = "No comparative decision. Rerun with matching trial coverage."
    elif not matching_local:
        decision = "No decision. Both setups need matching local check coverage."
    elif not available:
        decision = "No decision. Complete correctness results are required for both setups."
    elif regressed:
        decision = "Keep the baseline. The candidate regressed " + ", ".join(regressed)
        decision += (" despite improving " + ", ".join(improved) if improved else "") + "."
    elif br > ar:
        decision = "Candidate improved this task in this pilot; confirm on more tasks before adoption."
    elif improved:
        decision = ("Candidate improved " + ", ".join(improved) + ", but task completion tied below full. "
                    "Neither setup demonstrated a reliable solution on this task.")
    elif ar == br == 1:
        decision = "Both setups achieved full correctness; review the measured efficiency tradeoffs before adoption."
    else:
        decision = "Correctness tied below full completion; neither setup demonstrated a reliable solution on this task."
    return a, b, matched, decision


def _display_score(score):
    return f"{score['passed']}/{score['total']} ({rate(score):.1%})" if score and score["total"] else "N/A"


def _display_median(measure):
    return f"{measure['median']:.4g} (n={measure['n']})" if measure["median"] is not None else "N/A"


def comparison_table(a, b, matched):
    changes = {}
    lines = ["| Metric | Baseline | Candidate | Change |", "|---|---:|---:|---:|"]
    for key, label in correctness_metrics(a, b):
        av, bv = a.get(key), b.get(key)

        delta = (f"{100 * (rate(bv) - rate(av)):+.1f} pp"
                 if matched and av and bv and av["total"] and bv["total"] else "N/A")
        lines.append(f"| {label[0].upper() + label[1:]} | {_display_score(av)} | {_display_score(bv)} | {delta} |")
    if "local" in a or "local" in b:
        lines.append("| Attempts with local scores | "
                     f"{a.get('local_coverage', 0)} | {b.get('local_coverage', 0)} | — |")
    for key, label in PERFORMANCE_METRICS:
        av, bv = a[key], b[key]
        measured = matched and av["n"] == a["completion"]["total"] and bv["n"] == b["completion"]["total"]
        changes[key] = bv["median"] / av["median"] - 1 if measured and av["median"] else None
        delta = f"{changes[key]:+.1%}" if changes[key] is not None else "N/A"
        lines.append(f"| Median {label} | {_display_median(av)} | {_display_median(bv)} | {delta} |")
    lines.append(f"| Infrastructure failures | {a['infrastructure_failures']} | {b['infrastructure_failures']} | — |")
    if "local" in a or "local" in b:
        lines += ["", "F2P and P2P show upstream scores for Oracle tasks. "
                  "Verified completion requires a completed attempt and passing all applicable checks."]
    return lines, changes


def baseline_table(summary):
    lines = ["| Metric | Baseline |", "|---|---:|"]
    for key, label in correctness_metrics(summary):
        lines.append(f"| {label[0].upper() + label[1:]} | {_display_score(summary[key])} |")
    if "local" in summary:
        lines.append(f"| Attempts with local scores | {summary['local_coverage']} |")
    for key, label in PERFORMANCE_METRICS:
        lines.append(f"| Median {label} | {_display_median(summary[key])} |")
    lines.append(f"| Infrastructure failures | {summary['infrastructure_failures']} |")
    return lines


def render_baseline(run: Path, metadata, rows):
    summary = summarize(rows)
    settings = metadata["settings"]
    task_fingerprint = fingerprint(metadata["task_inputs"])
    setup_release = metadata["published_setup"]["release"]
    lines = ["# Harness Lab measured baseline", "",
             f"Measured `{metadata['task']}` with model `{settings['model']}`.", "",
             *baseline_table(summary), "",
             "Timeouts count as incomplete. Infrastructure failures are tracked separately. "
             "N/A indicates unavailable measurements.", "",
             "## Provenance", "",
             f"- Harness `{settings['harness']}`, backend `{settings['backend']}`, CLI version `{settings['agent_version']}`.",
             f"- Profile `{settings['profile']}`.",
             f"- Reasoning effort `{settings['reasoning_effort']}` and timeout {settings['timeout_seconds']} seconds.",
             f"- Task input fingerprint `{task_fingerprint}`.",
             f"- Published setup `{setup_release}`.",
             f"- Run directory `{run}` contains `baseline/run.json` and `baseline/results.json`.", "",
             f"## Attempts ({len(rows)})", "",
             "| Attempt | Outcome | Execution status | Isolation | Evidence relative to run directory |",
             "|---|---|---|---|---|"]
    attempts = []
    for row in rows:
        trial = Path("baseline") / row["trial"]
        evidence = {"result": (trial / "result.json").as_posix(), "inputs": (trial / "inputs.json").as_posix()}
        for directory in ("agent", "verifier"):
            if (run / trial / directory).is_dir():
                evidence[directory] = (trial / directory).as_posix()
        execution_status = row["execution_status"]
        attempts.append({"trial": row["trial"], "status": row["status"],
                         "execution_status": execution_status, "isolation": row["isolation"], "evidence": evidence})
        paths = ", ".join(f"`{path}`" for path in evidence.values())
        lines.append(f"| {row['trial']} | {row['status']} | {execution_status} | {row['isolation']} | {paths} |")

    (run / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_json(run / "report.json", {"schema": SCHEMA, "task": metadata["task"], "settings": settings,
                                     "task_input_fingerprint": task_fingerprint, "published_setup": setup_release,
                                     "manifest": "baseline/run.json", "results": "baseline/results.json",
                                     "baseline": summary, "attempts": attempts})


def render_report(run: Path, baseline_path: Path, before_meta, before, after_meta, after):
    a, b, matched, decision = compare_results(before, after)
    has_skill = bool(after_meta.get("candidate"))
    warning = comparison_warning(before, after, change_type="skill") if has_skill else None
    observed_changes = observed_skill_changes(before, after) if has_skill else []
    if warning:
        decision = f"Exploratory results. {warning} Skill attribution and deltas are unavailable."
    metrics, changes = comparison_table(a, b, matched and not warning)
    candidate_name = after_meta.get("candidate", {}).get("name", "candidate")
    baseline_name = (before_meta.get("candidate") or {}).get("name", "published setup")
    lines = ["# Harness Lab measured comparison", "", decision, "",
             f"Task: `{after_meta['task']}`. Candidate: `{candidate_name}`. Model: `{after_meta['settings']['model']}`.", "",
             f"Baseline: `{baseline_name}` at `{baseline_path}`. Coverage: {len(before)} baseline and {len(after)} candidate trials.", "",
             *metrics, "",
              "Timeouts count as incomplete; infrastructure failures are shown separately. Deltas require matching trial coverage. "
              "Usage and cost are reported only when supplied by the backend; N/A is not zero.", "",
              "This is a task-level pilot, not evidence of general capability or statistical significance. "
              "Inspect each trial's trace and verifier logs before adoption.", "",
              "## Provenance", "", f"- Harness: `{after_meta['settings']['harness']}`; backend: `{after_meta['settings']['backend']}`.",
              f"- Requested model: `{after_meta['settings']['model'] or 'backend default (see trial provenance)'}`.",
              f"- Task input fingerprint: `{fingerprint(after_meta['task_inputs'])}`.",
              f"- Published setup: `{after_meta.get('published_setup', {}).get('release', 'see run.json')}`.",
              f"- Baseline arm manifest: `{baseline_path / 'run.json'}`; candidate arm manifest: `{run / 'candidate/run.json'}`.",
              "- Frozen task, candidate, setup hashes, execution provenance and raw measurements are saved beside this report.", ""]
    for label, metadata in (("Baseline", before_meta), ("Candidate", after_meta)):
        skills = [entry["path"] for entry in metadata.get("declared_skills", metadata.get("setup", {}).get("files", []))
                  if "/skills/" in entry["path"] and entry["path"].endswith("/SKILL.md")]
        lines += [f"{label} declared skill files: " + (", ".join(f"`{p}`" for p in skills) or "none") + ".", ""]
    if has_skill:
        lines += ["| Attempt | Baseline profile | Baseline isolation | Baseline discovery | Candidate profile | "
                  "Candidate isolation | Candidate discovery | Observed skill change |", "|---|---|---|---|---|---|---|---|"]
        for i, (baseline_trial, candidate_trial) in enumerate(zip_longest(before, after, fillvalue={})):
            trial = baseline_trial.get("trial") or candidate_trial.get("trial") or str(i + 1)
            cells = [trial]
            for row in (baseline_trial, candidate_trial):
                cells.extend([row.get("profile", "unknown"), row.get("isolation", "unknown"),
                              row.get("skill_exposure", {}).get("status", "unknown")])
            cells.append(observed_changes[i] if i < len(observed_changes) else "unverified")
            lines.append("| " + " | ".join(cells) + " |")
        lines += [""]
    lines += ["Skill discovery reflects the first inference request. Invocation evidence is unavailable. "
              "Relative changes are retained without display rounding in `report.json`.", ""]
    (run / "report.md").write_text("\n".join(lines), encoding="utf-8")
    report = {"schema": SCHEMA, "decision": decision, "baseline": str(baseline_path),
              "before": a, "after": b, "matched_coverage": matched, "relative_changes": changes}
    if has_skill:
        report["comparison_warning"] = warning
        report["observed_skill_changes"] = observed_changes
        report["skill_exposure"] = {label: [row.get("skill_exposure") for row in rows]
                                    for label, rows in (("baseline", before), ("candidate", after))}
    write_json(run / "report.json", report)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="harness-lab eval", description=__doc__)
    parser.add_argument("--harness", choices=("codex",), required=True,
                        help="Harness to run")
    parser.add_argument("--task", help="Work to evaluate with --perspective, or a single benchmark name or directory")
    parser.add_argument("--perspective", help="Select a curated suite in combination with --task")
    changes = parser.add_mutually_exclusive_group()
    changes.add_argument("--change", nargs=2, metavar=("TYPE", "PATH"),
                         help="Compare a change of type skill (directory) or instructions (Markdown file) against the baseline")
    changes.add_argument("--skill", type=Path, help="Shortcut for --change skill DIR")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--baseline", type=Path,
                        help="Reuse a saved measured arm or a comparison's candidate with a change (isolated runner)")
    parser.add_argument("--model", required=True, help="Exact provider model ID (recorded in every trial)")
    parser.add_argument("--model-fingerprint", help="Trusted model artifact hash or immutable provider revision")
    parser.add_argument("--agent-version", help="Require this exact installed Codex version")
    parser.add_argument("--profile", choices=("everyday", "clean"),
                        help="Codex profile (defaults to everyday for native runs and clean for endpoint runs)")
    parser.add_argument("--reasoning-effort", choices=("minimal", "low", "medium", "high", "xhigh"), default="high")
    parser.add_argument("--timeout-seconds", type=int, default=600)
    parser.add_argument("--output", type=Path, help="Markdown report file (defaults to the current directory)")
    parser.add_argument("--work", type=Path, default=Path(".evals"), help="Artifact directory for the isolated runner")
    parser.add_argument("--grader-python", type=Path, default=Path(sys.executable))
    args = parser.parse_args(argv)
    try:
        if args.repeats < 1 or args.timeout_seconds < 1:
            raise ValueError("--repeats and --timeout-seconds must be positive")
        change_type, source, skill_inputs = None, None, None
        if args.change:
            change_type, source = args.change
        elif args.skill:
            change_type, source = "skill", args.skill
        if args.baseline and source is None:
            raise ValueError("--baseline requires --change or --skill")
        if source is not None:
            source = Path(source).expanduser().resolve()
            if change_type == "skill":
                if not (source / "SKILL.md").is_file():
                    raise ValueError("A skill change requires a directory containing SKILL.md")
                skill_inputs = inventory(source)
            elif change_type == "instructions":
                if not source.is_file():
                    raise ValueError("An instructions change requires a replacement Markdown file")
            else:
                raise ValueError(f"Unknown change type {change_type!r}. Choose skill or instructions.")
        endpoint = os.environ.get("HARNESS_LAB_INFERENCE_URL")
        profile = args.profile or ("clean" if endpoint else "everyday")
        if endpoint and profile != "clean":
            raise ValueError("The endpoint runner requires --profile clean")
        if endpoint and change_type == "instructions":
            raise ValueError("Instruction replacement uses the native Codex runner. Unset HARNESS_LAB_INFERENCE_URL.")
        suite = None
        if args.perspective is not None or args.task in {name for name, _ in SUITES}:
            suite = (args.task, args.perspective)
            if suite not in SUITES:
                available = ", ".join(f"--task {name} --perspective {view}" for name, view in SUITES)
                raise ValueError(f"Select a supported task and perspective. Available: {available}")
            if endpoint:
                raise ValueError("Suites use the native Codex runner. Unset HARNESS_LAB_INFERENCE_URL.")
            tasks = [task_source(name) for name in SUITES[suite]]
        else:
            tasks = [task_source(args.task or ("serving" if endpoint else "release-verification"))]
        python = args.grader_python.expanduser().absolute()
        runtime = grader_runtime(python)
        binary = shutil.which("codex")
        if not binary:
            raise ValueError("Codex CLI is required")
        version = subprocess.check_output([binary, "--version"], text=True).strip().removeprefix("codex-cli ")
        if args.agent_version and args.agent_version != version:
            raise ValueError(f"Installed Codex {version} differs from --agent-version {args.agent_version}")
        settings = {"harness": args.harness, "model": args.model, "reasoning_effort": args.reasoning_effort,
                    "repeats": args.repeats, "timeout_seconds": args.timeout_seconds, "agent_version": version,
                    "profile": profile,
                    "agent_binary_sha256": hashlib.sha256(Path(binary).resolve().read_bytes()).hexdigest()}
        output = args.output.expanduser().resolve() if args.output else None
        if output and output.is_dir():
            raise ValueError("--output expects a report file path")
        if not endpoint:
            from .native import run
            if args.baseline:
                raise ValueError("--baseline is available with the isolated endpoint runner")
            if output is None:
                timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
                output = Path.cwd() / f"harness-lab-report-{timestamp}.md"
            return run(tasks, settings, source, binary, python, runtime, output, change_type=change_type, suite=suite)
        task = tasks[0]
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("Inference endpoint must be an HTTP(S) base URL without credentials or query")
        settings.update({"backend": "isolated-codex",
                    "inference_identity": {"endpoint": endpoint,
                                           "model_artifact": args.model_fingerprint or os.environ.get("HARNESS_LAB_MODEL_ARTIFACT")},
                    "grader_identity": {**{key: runtime[key] for key in ("python_sha256", "python_version", "packages")},
                                        "driver_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                        "grading_sha256": hashlib.sha256(Path(__file__).with_name("grading.py").read_bytes()).hexdigest()},
                    "execution_sha256": fingerprint({name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                                                     for name in ("execution.py", "exposure.py")})})
        saved = load_baseline(args.baseline.resolve(), task, settings) if args.baseline else None
        runs = args.work.expanduser().resolve() / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        run = Path(tempfile.mkdtemp(prefix="eval-", dir=runs))
        print(f"Run directory: {run}", flush=True)
        # All solving inputs are frozen before any arm executes.
        frozen_skill = None
        if source is not None:
            frozen_skill = run / "inputs" / "skill" / source.name
            copy_input(source, frozen_skill, expected=skill_inputs)
        frozen_task = run / "inputs" / "task"
        task = freeze_task(task, frozen_task, preserve_source=True)
        if frozen_skill is None:
            baseline_meta, rows = execute_arm(run / "baseline", task, settings, None, python, runtime)
            render_baseline(run, baseline_meta, rows)
        else:
            rows = execute_comparison(run, task, settings, frozen_skill, skill_inputs, python, runtime, saved)
        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(run / "report.md", output)
        print(f"Report: {output or run / 'report.md'}", flush=True)
        if frozen_skill is not None:
            print(read_json(run / "report.json")["decision"], flush=True)
        if any(r["status"] not in {"passed", "failed", "timeout"} for r in rows):
            return 2
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"harness-lab eval: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
