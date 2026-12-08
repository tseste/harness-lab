"""The harness-lab command line entry point."""

import argparse
from pathlib import Path
import sys

from . import __version__
from .setup import HARNESSES, apply_setup


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "eval":
        from .evaluation import main as eval_main
        return eval_main(argv[1:])
    parser = argparse.ArgumentParser(prog="harness-lab", description="Install published agent setup and evaluate changes.")
    parser.add_argument("--version", action="version", version=f"harness-lab {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="Apply the pinned project-local setup.")
    setup.add_argument("harness", choices=HARNESSES)
    setup.add_argument("--project", type=Path, default=Path.cwd())
    commands.add_parser("eval", help="Prepare, run, and compare evaluations.")
    args = parser.parse_args(argv)
    try:
        result = apply_setup(args.project, args.harness)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"harness-lab: {error}\n")
    print(f"Installed {args.harness} setup {result['release']} in {args.project.resolve()}")
    print(f"Recorded manifest {result['manifest_sha256']} in .harness-lab/setup.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
