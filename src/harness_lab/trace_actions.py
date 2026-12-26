"""Bounded, payload-free observations shared by both hosts and offline analysis."""

import re
import shlex


MAX_ACTIONS = 256
ACTIONS = frozenset({"edit", "test_passed", "test_failed", "test_unknown", "other"})
_TEST_COMMANDS = {
    ("pytest",), ("go", "test"), ("cargo", "test"), ("npm", "test"), ("npm", "run", "test"),
    ("yarn", "test"), ("pnpm", "test"), ("bun", "test"), ("dotnet", "test"), ("mvn", "test"),
    ("gradle", "test"), ("gradlew", "test"), ("jest",), ("vitest",), ("rspec",),
}


def valid_actions(actions):
    return (isinstance(actions, list) and len(actions) <= MAX_ACTIONS
            and all(isinstance(item, str) and item in ACTIONS for item in actions))


def _test_command(command):
    """Recognize simple invocations only. Never attribute a pipeline's exit to a test."""
    if not isinstance(command, str) or len(command) > 8192:
        return False
    try:
        args = shlex.split(command)
        if (len(args) == 3 and args[0].split("/")[-1] in ("bash", "sh", "zsh")
                and args[1] in ("-c", "-lc")):
            command = args[2]
            args = shlex.split(command)
    except ValueError:
        return False
    if not args or any(c in command for c in ";&|\n`$<>"):
        return False
    if args[:2] == ["uv", "run"]:
        args = args[2:]
    if not args:
        return False
    args[0] = args[0].split("/")[-1]
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", args[0]):
        return len(args) >= 3 and args[1] == "-m" and args[2] in ("pytest", "unittest")
    return any(tuple(args[:len(prefix)]) == prefix for prefix in _TEST_COMMANDS)


def command_action(command, exit_code):
    if not _test_command(command):
        return "other"
    if type(exit_code) is not int:
        return "test_unknown"
    return "test_passed" if exit_code == 0 else "test_failed"


class ActionLog:
    def __init__(self):
        self.items = []
        self.truncated = False

    def append(self, action):
        if len(self.items) < MAX_ACTIONS:
            self.items.append(action)
        else:
            self.truncated = True

    def export(self, complete):
        return {"actions": self.items, "actions_complete": complete and not self.truncated}
