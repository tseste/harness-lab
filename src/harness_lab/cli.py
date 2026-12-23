"""The harness-lab command line entry point."""

import argparse
import json
from pathlib import Path
import sys

from . import __version__
from .setup import HARNESSES, apply_setup, published_root, setup_receipt, uninstall_setup


def _reviewer_skill_ids(harness: str) -> list[str]:
    roles = json.loads((published_root() / "setups/roles.json").read_bytes())
    return sorted({
        skill.get("host_ids", {}).get(harness, skill["id"])
        for role in roles
        for skill in role["skills"]
    })


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "eval":
        from .evaluation import main as eval_main
        return eval_main(argv[1:])
    parser = argparse.ArgumentParser(prog="harness-lab", description="Manage published agent setups and run evaluations.")
    parser.add_argument("--version", action="version", version=f"harness-lab {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="Apply the pinned project-local setup.")
    uninstall = commands.add_parser("uninstall", help="Remove the pinned project-local setup.")
    for command in (setup, uninstall):
        command.add_argument("harness", choices=HARNESSES)
        command.add_argument("--project", type=Path, default=Path.cwd())
    uninstall.add_argument("--legacy", action="store_true", help="Use the pre-isolation setup receipt.")
    commands.add_parser("eval", help="Measure a Codex baseline or compare a supplied change.")
    args = parser.parse_args(argv)
    try:
        if args.command == "uninstall":
            removal = uninstall_setup(args.project, args.harness, legacy=args.legacy)
        else:
            reviewer_skills = _reviewer_skill_ids(args.harness)
            result = apply_setup(args.project, args.harness)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"harness-lab: {error}\n")
    project = args.project.resolve()
    if args.command == "uninstall":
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
    else:
        print(f"Installed {args.harness} setup {result['release']} in {project}")
        print(f"Recorded manifest {result['manifest_sha256']} in {setup_receipt(args.harness)}")
        skill_directory = result["skill_directory"]
        skill_root = project / skill_directory
        try:
            missing = [skill for skill in reviewer_skills
                       if not (skill_root / skill / "SKILL.md").is_file()]
        except OSError as error:
            print(f"Could not check project reviewer skills in {skill_directory} ({error})", file=sys.stderr)
        else:
            if missing:
                print(f"Reviewer skills without a local SKILL.md under {skill_directory}")
                for skill in missing:
                    print(f"  {skill}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
