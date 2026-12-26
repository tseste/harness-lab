"""The harness-lab command line entry point."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from . import __version__


_SKILL_ID = re.compile(r"[A-Za-z0-9_-]+(?::[A-Za-z0-9_-]+)*")


def _reviewer_skill_ids(build: Path, harness: str) -> list[str]:
    from .setup import _linked_path

    path = build / "roles.json"
    if _linked_path(path):
        raise ValueError(f"Expected regular reviewer skill metadata: {path}")
    if not path.exists():
        return []
    if not path.is_file():
        raise ValueError(f"Expected regular reviewer skill metadata: {path}")
    try:
        roles = json.loads(path.read_bytes())
        if not isinstance(roles, list):
            raise ValueError("Expected a list of roles")
        identifiers = set()
        for role in roles:
            skills = role["skills"]
            if not isinstance(skills, list):
                raise ValueError("Expected a list of skills")
            for skill in skills:
                default = skill["id"]
                overrides = skill.get("host_ids", {})
                if not isinstance(overrides, dict):
                    raise ValueError("Expected a mapping of harnesses to skill IDs")
                if any(not isinstance(identifier, str) or not _SKILL_ID.fullmatch(identifier)
                       for identifier in (default, *overrides.values())):
                    raise ValueError("Expected exact reviewer skill IDs")
                identifiers.add(overrides.get(harness, default))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Invalid reviewer skill metadata in {path} ({error})") from error
    return sorted(identifiers)


def _prepare_evaluation(project: Path, harness: str) -> None:
    from .acquisition import cache_root
    from .evaluation import DATA, grader_runtime
    from .index import load_registry
    from .setup import _linked_path
    from .setup_layout import PROJECT_LAYOUT

    registry = load_registry(DATA / "index")
    cache = cache_root()
    if _linked_path(cache):
        raise ValueError(f"Expected a benchmark cache directory, found a link at {cache}")
    home = Path.home()
    protected = [home / scope for scope, _, _ in PROJECT_LAYOUT.values()]
    protected.extend([home / ".agents", home / ".config/opencode"])
    if config_home := os.environ.get("XDG_CONFIG_HOME"):
        protected.append(Path(config_home).expanduser() / "opencode")
    protected.extend(Path(value).expanduser()
                     for variable in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "HERMES_HOME", "OPENCODE_CONFIG_DIR")
                     if (value := os.environ.get(variable)))
    try:
        cache_location = cache.resolve()
        home_location = home.resolve()
        if project != home_location or cache_location != home_location / ".cache/harness-lab":
            protected.append(project)
        if any(cache.is_relative_to(directory) or cache_location.is_relative_to(directory.resolve())
               for directory in protected):
            raise ValueError("Set HARNESS_LAB_CACHE to an absolute path outside the project and harness configuration.")
    except RuntimeError as error:
        raise ValueError(f"Could not resolve the benchmark cache location at {cache} ({error})") from error
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    print(f"Prepared evaluation tooling for {harness}")
    print(f"Verified the Engineering Index ({len(registry)} tasks)")
    print(f"Benchmark cache directory {cache}")

    command = "claude" if harness == "claude-code" else harness
    if executable := shutil.which(command):
        print(f"Found the {command} CLI on PATH at {executable}")
    else:
        print(f"Install the {command} CLI and add it to PATH to run {harness}")
    if harness not in {"codex", "opencode"}:
        print(f"Evaluation for {harness} is manual. See benchmarks/subscriptions.md for the comparison procedure.")
        return

    try:
        runtime = grader_runtime(Path(sys.executable))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("The grader needs a Python environment with pytest==9.1.0 and its dependencies.")
        if isinstance(error, ValueError):
            print(error)
        print("Install the harness-lab[eval] extra or pass --grader-python PATH when evaluating.")
    else:
        print(f"Found grader pytest {runtime['pytest']} in {sys.executable}")

    if sys.platform == "linux" and shutil.which("bwrap"):
        print("Found bubblewrap on PATH for filesystem isolation and executable-code grading")
    else:
        print("Verified filesystem isolation and executable-code grading require Linux with bubblewrap")
    print(f"From the project directory, preview tasks with harness-lab eval --harness {harness} --dry-run")
    if harness == "codex":
        print("For a native measured run, sign in with codex login and pass --model MODEL_ID to eval")
    else:
        print("For a native measured run, connect your provider in OpenCode and pass --model PROVIDER/MODEL to eval")


def _print_apply_result(project: Path, harness: str, receipt: dict, reviewer_skills: list[str]) -> None:
    from .setup import setup_receipt

    print(f"Installed {harness} setup {receipt['release']} in {project}")
    print(f"Recorded manifest {receipt['manifest_sha256']} in {setup_receipt(harness)}")
    skill_directory = receipt["skill_directory"]
    skill_root = project / skill_directory
    try:
        missing = []
        for skill in reviewer_skills:
            name = Path(skill)
            if name.anchor or not (skill_root / name / "SKILL.md").is_file():
                missing.append(skill)
    except OSError as error:
        print(f"Could not check project reviewer skills in {skill_directory} ({error})", file=sys.stderr)
    else:
        if missing:
            print(f"Reviewer skills without a local SKILL.md under {skill_directory}")
            for skill in missing:
                print(f"  {skill}")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "analyze":
        from .analysis import main as analyze_main
        return analyze_main(argv[1:])
    if argv and argv[0] == "eval":
        from .evaluation import main as eval_main
        return eval_main(argv[1:])
    from .setup_layout import HARNESSES

    parser = argparse.ArgumentParser(prog="harness-lab", description="Measure agent performance and apply agent builds.",
                                     allow_abbrev=False)
    parser.add_argument("--version", action="version", version=f"harness-lab {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", allow_abbrev=False,
                                help="Prepare evaluation tooling and check local readiness.")
    apply = commands.add_parser("apply", allow_abbrev=False,
                                help="Install a selected build for a project harness.")
    uninstall = commands.add_parser("uninstall", allow_abbrev=False,
                                    help="Remove a project-local setup using its receipt.")
    for command in (setup, uninstall):
        command.add_argument("harness", choices=HARNESSES)
    for command in (setup, apply, uninstall):
        command.add_argument("--project", type=Path, default=Path.cwd(), help="Project directory (defaults to the current directory).")
    apply.add_argument("--harness", choices=HARNESSES, required=True)
    apply.add_argument("build", type=Path, help="Local build directory or packaged builds/staff-engineer.")
    apply.add_argument("--clean", action="store_true",
                       help="Reset the selected harness's project configuration, including manual setup. "
                            "Back up replaced files outside the project and print the backup path.")
    apply.add_argument("--shared", action="store_true",
                       help="Extend --clean to shared project context (AGENTS.md, AGENTS.override.md, and .agents/skills).")
    uninstall.add_argument("--build", type=Path, help="Build used for the installed setup (defaults to builds/staff-engineer).")
    uninstall.add_argument("--legacy", action="store_true", help="Use the pre-isolation setup receipt.")
    commands.add_parser("eval", help="Measure a native agent baseline or compare a supplied change.")
    commands.add_parser("analyze", help="Explain saved attempts offline.")
    args = parser.parse_args(argv)
    if args.command == "apply" and args.shared and not args.clean:
        apply.error("--shared requires --clean")
    try:
        from .setup import apply_setup, resolve_build, uninstall_setup

        project = args.project.expanduser().resolve(strict=True)
        if not project.is_dir():
            raise ValueError(f"Expected a project directory at {project}")
        if args.command == "setup":
            _prepare_evaluation(project, args.harness)
            return 0
        if args.command == "apply":
            build = resolve_build(args.build)
            manifest = build / "manifest.json"
            reviewer_skills = _reviewer_skill_ids(build, args.harness)
            if args.clean:
                from .clean_apply import apply_clean

                receipt, backup = apply_clean(project, args.harness, manifest_path=manifest, shared=args.shared)
                if backup is not None:
                    print(f"Backed up project context to {backup}")
            else:
                receipt = apply_setup(project, args.harness, manifest_path=manifest)
            _print_apply_result(project, args.harness, receipt, reviewer_skills)
            return 0
        manifest = resolve_build(args.build) / "manifest.json" if args.build is not None else None
        removal = uninstall_setup(project, args.harness, legacy=args.legacy, manifest_path=manifest)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"harness-lab: {error}\n")

    qualifier = " legacy" if args.legacy else ""
    if removal.unresolved_guidance:
        print(f"Uninstall incomplete for {args.harness}{qualifier} setup in {project}")
    elif removal.found:
        print(f"Uninstalled {args.harness}{qualifier} setup in {project}")
    else:
        print(f"No {args.harness}{qualifier} setup receipt in {project}")
    for target in removal.kept:
        print(f"Kept edited file {target}")
    if removal.unresolved_guidance:
        print(f"Restore or remove the managed guidance in {removal.unresolved_guidance}, then rerun uninstall.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
