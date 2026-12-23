"""Destructive build replacement is explicit, project-scoped and recoverable."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness_lab.cli import main
from harness_lab.setup import _atomic_write

BUILD = "builds/staff-engineer"


def files(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file()}


class CleanApplicationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.root / "project"
        self.state = self.root / "state"
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=str(self.state),
                                     HOME=str(self.root / "home"), USERPROFILE=str(self.root / "home")))
        self.seed(".git/fixture", "git")
        self.seed("AGENTS.md", "shared guidance")
        self.seed(".agents/skills/shared/SKILL.md", "shared skill")
        self.seed("README.md", "project")

    def seed(self, relative, value):
        path = self.project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
        return path

    def apply(self, harness, *flags, build=BUILD, expected=0):
        console = StringIO()
        with redirect_stdout(console), redirect_stderr(console):
            try:
                status = main(["apply", "--harness", harness, build, "--project", str(self.project), *flags])
            except SystemExit as error:
                status = error.code
        self.assertEqual(status, expected, console.getvalue())
        return console.getvalue()

    def test_reset_includes_manual_settings_without_receipt_and_preserves_private_data(self):
        for name in (".codex/auth.json", ".codex/history.jsonl", ".codex/sessions/log",
                     ".codex/notes.txt", ".claude/settings.json", "CLAUDE.md"):
            self.seed(name, "untouched")
        untouched = files(self.project)
        old = [".codex/config.toml", ".codex/hooks.json", ".codex/agents/manual.toml",
               ".codex/skills/manual/SKILL.md", ".codex/rules/old.md"]
        for path in old:
            self.seed(path, 'developer_instructions = "manual"')
        before = files(self.project)
        self.apply("codex", expected=1)
        self.assertEqual(files(self.project), before)
        output = self.apply("codex", "--clean")
        self.assertIn("backed up", output.lower())
        self.assertIn(str(self.state), output)
        after = files(self.project)
        self.assertEqual({name: after[name] for name in untouched}, untouched)
        self.assertIn(".codex/agents/staff-code-reviewer.toml", after)
        self.assertNotIn(b"manual", after[".codex/config.toml"])
        backup = files(self.state)
        for path in old:
            self.assertTrue(any(name.endswith(path) and data == before[path] for name, data in backup.items()), path)
            if path != ".codex/config.toml":
                self.assertNotIn(path, after)
        self.assertNotIn(b"untouched", backup.values())
        if os.name == "posix":
            for config in self.state.rglob("config.toml"):
                self.assertEqual(config.stat().st_mode & 0o077, 0)

    def test_shared_requires_opt_in_and_backups_are_independent(self):
        self.seed(".codex/agents/a.toml", "first")
        self.apply("codex", "--clean")
        prior = files(self.state)
        self.assertIn(b"first", prior.values())
        self.seed(".codex/agents/b.toml", "second")
        self.apply("codex", "--clean", "--shared")
        for path in ("AGENTS.md", ".agents/skills/shared/SKILL.md", ".codex/agents/b.toml"):
            self.assertFalse((self.project / path).exists())
        backups = files(self.state)
        for path, data in prior.items():
            self.assertEqual(backups[path], data)
        for data in (b"shared guidance", b"shared skill", b"second"):
            self.assertIn(data, backups.values())

    def test_other_hosts_replace_only_their_own_project_setup(self):
        for harness, old in (("claude-code", ".claude/settings.json"),
                             ("opencode", ".opencode/opencode.json"), ("hermes", ".hermes/config.yaml")):
            with self.subTest(harness=harness):
                self.seed(old, "old-" + harness)
                self.seed(".codex/config.toml", "keep")
                self.apply(harness, "--clean")
                self.assertIn(("old-" + harness).encode(), files(self.state).values())
                self.assertNotEqual(files(self.project).get(old), ("old-" + harness).encode())
                self.assertEqual((self.project / ".codex/config.toml").read_text(), "keep")
                self.assertTrue((self.project / "AGENTS.md").exists())

    def test_unavailable_external_backup_leaves_every_input_intact(self):
        self.seed(".codex/config.toml", "manual")
        blocked = self.seed("blocked", "a file")
        before = files(self.project)
        for state in (self.project / "backups", blocked):
            with patch.dict(os.environ, XDG_STATE_HOME=str(state)):
                self.apply("codex", "--clean", "--shared", expected=1)
                self.assertEqual(files(self.project), before)

    @unittest.skipUnless(os.name == "posix", "POSIX file modes")
    def test_backup_keeps_executable_hooks_private_and_restorable(self):
        hook = self.seed(".codex/hooks/on-start", "#!/bin/sh")
        hook.chmod(0o755)
        self.apply("codex", "--clean")
        saved, = self.state.rglob("on-start")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o700)

    def test_backup_handles_different_path_and_handle_metadata(self):
        from types import SimpleNamespace
        from harness_lab.clean_apply import _backup_file

        source = self.seed(".codex/config.toml", "manual")
        target = self.root / "backup"
        observed = source.lstat()
        fields = ("st_dev", "st_ino", "st_mode", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
        handle = SimpleNamespace(**{key: getattr(observed, key) for key in fields})
        handle.st_ctime_ns += 100
        with patch("harness_lab.clean_apply.os.fstat", return_value=handle):
            _backup_file(source, target, observed)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        handle.st_ino += 1
        with patch("harness_lab.clean_apply.os.fstat", return_value=handle):
            with self.assertRaises(ValueError):
                _backup_file(source, self.root / "replaced", observed)

    def test_changes_during_backup_abort_the_reset(self):
        from harness_lab.clean_apply import _backup_file

        path = self.seed(".codex/config.toml", "old")

        def mutate(source, destination):
            destination.write(source.read())
            path.write_text("changed during backup")

        with patch("harness_lab.clean_apply.shutil.copyfileobj", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "changed"):
                _backup_file(path, self.root / "backup", path.lstat())

    def test_failed_backup_restores_every_selected_file(self):
        self.seed(".codex/config.toml", "old")
        self.seed(".codex/agents/mine.toml", "manual")
        before = files(self.project)
        with patch("harness_lab.clean_apply.shutil.copyfileobj", side_effect=OSError("disk full")):
            output = self.apply("codex", "--clean", "--shared", expected=1)
        self.assertIn("disk full", output)
        self.assertEqual(files(self.project), before)
        self.assertFalse(list(self.project.glob(".harness-lab-clean-*")))
        self.assertEqual(files(self.state), {})

    def test_failed_install_restores_manual_setup(self):
        self.seed(".codex/config.toml", "old")
        self.seed(".codex/agents/mine.toml", "custom")
        before = files(self.project)
        self.apply("codex", "--clean", "--shared", build="builds/missing", expected=1)
        self.assertEqual(files(self.project), before)

        def fail(path, content):
            if path.name == "staff-code-reviewer.toml":
                raise OSError("test interruption")
            _atomic_write(path, content)

        with patch("harness_lab.setup._atomic_write", side_effect=fail):
            self.apply("codex", "--clean", "--shared", expected=1)
        self.assertEqual(files(self.project), before)

    @unittest.skipIf(os.name == "nt", "requires POSIX links")
    def test_clean_cannot_follow_a_link_out_of_the_project(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "config.toml").write_text("private")
        (self.project / ".codex").symlink_to(outside)
        self.apply("codex", "--clean", expected=1)
        self.assertEqual(files(outside), {"config.toml": b"private"})
        self.assertTrue((self.project / ".codex").is_symlink())
