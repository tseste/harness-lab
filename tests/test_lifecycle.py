"""Public CLI acceptance tests for project setup ownership and removal."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
import os
import shutil
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from harness_lab.cli import main
from harness_lab.setup import _atomic_write


LAYOUTS = {
    "codex": (".codex", ".codex/config.toml", ".codex/agents/staff-code-reviewer.toml"),
    "claude-code": (".claude", ".claude/rules/harness-lab.md", ".claude/agents/staff-code-reviewer.md"),
    "opencode": (".opencode", ".opencode/opencode.json", ".opencode/agents/staff-code-reviewer.md"),
    "hermes": (".hermes", ".hermes/skills/harness-lab-project-guidance/SKILL.md",
               ".hermes/skills/staff-code-reviewer/SKILL.md"),
}
GUIDES = ("JUDGMENT.md", "ROUTING.md", "production-ml-working-agreement.md")


def snapshot(project):
    return {path.relative_to(project).as_posix(): path.read_bytes()
            for path in project.rglob("*") if path.is_file()}


class LifecycleTests(unittest.TestCase):
    def command(self, project, *args, status=0):
        console = StringIO()
        with redirect_stdout(console), redirect_stderr(console):
            try:
                result = main([*args, "--project", str(project)])
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, console.getvalue())
        return console.getvalue()

    def test_setup_only_prepares_evaluation_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project, home, cache = root / "project", root / "home", root / "cache"
            (project / ".codex").mkdir(parents=True)
            (project / ".codex/config.toml").write_text('developer_instructions = "mine"')
            (home / ".codex").mkdir(parents=True)
            (home / ".codex/auth.json").write_text("private")
            before = snapshot(project), snapshot(home)
            with patch.dict(os.environ, HOME=str(home), CODEX_HOME=str(home / ".codex"),
                            HARNESS_LAB_CACHE=str(cache)), patch("harness_lab.acquisition.download",
                                                               side_effect=AssertionError):
                for harness in LAYOUTS:
                    for _ in range(2):
                        output = self.command(project, "setup", harness)
                        self.assertIn("eval", output.lower())
                        self.assertNotIn("staff-code-reviewer", output)
                        self.assertEqual((snapshot(project), snapshot(home)), before)
                        self.assertTrue(cache.is_dir())

    def test_setup_from_home_uses_the_tool_cache_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with patch.dict(os.environ, HOME=tmp, USERPROFILE=tmp, XDG_CACHE_HOME=str(home / ".cache")):
                os.environ.pop("HARNESS_LAB_CACHE", None)
                self.command(home, "setup", "codex")
                self.assertTrue((home / ".cache/harness-lab").is_dir())
                self.assertEqual(list(home.iterdir()), [home / ".cache"])

    def test_setup_wont_populate_a_cache_under_project_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            with patch.dict(os.environ, HARNESS_LAB_CACHE=str(project / ".codex/eval-cache")):
                self.command(project, "setup", "codex", status=1)
            self.assertEqual(list(project.iterdir()), [])

    def test_apply_requires_selected_build_and_shared_requires_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            self.command(project, "apply", "--harness", "codex", status=2)
            self.command(project, "apply", "--harness", "codex", "builds/staff-engineer", "--shared", status=2)
            for flags in (("--cle",), ("--clean", "--sha")):
                self.command(project, "apply", "--harness", "codex", "builds/staff-engineer", *flags, status=2)
            self.command(project, "apply", "--harness", "codex", "builds/not-real", status=1)
            self.assertEqual(list(project.iterdir()), [])

    def test_apply_reads_selected_local_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            build = root / "local"
            shutil.copytree(Path(__file__).resolve().parents[1] / "builds/staff-engineer", build)
            path = build / "manifest.json"
            manifest = json.loads(path.read_bytes())
            manifest.update(name="local", release="v8.0.0")
            host_path = build / manifest["harnesses"]["codex"]["manifest"]
            host = json.loads(host_path.read_bytes())
            role = next(entry for entry in host["files"] if entry["target"].endswith("staff-code-reviewer.toml"))
            actor = build / role["source"]
            actor.write_bytes(actor.read_bytes() + b"\n# local variant\n")
            role["sha256"] = hashlib.sha256(actor.read_bytes()).hexdigest()
            host_path.write_text(json.dumps(host))
            manifest["harnesses"]["codex"]["sha256"] = hashlib.sha256(host_path.read_bytes()).hexdigest()
            path.write_text(json.dumps(manifest))
            self.command(project, "apply", "--harness", "codex", str(build))
            receipt = json.loads((project / ".codex/harness-lab/setup.json").read_bytes())
            self.assertEqual(receipt["release"], "v8.0.0")
            self.assertEqual(receipt["manifest_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual((project / role["target"]).read_bytes(), actor.read_bytes())
            self.command(project, "uninstall", "codex", "--build", str(build))
            self.assertEqual(snapshot(project), {})
            manifest["release"] = None
            path.write_text(json.dumps(manifest))
            self.command(project, "apply", "--harness", "codex", str(build), status=1)
            self.assertEqual(snapshot(project), {})

    def test_apply_reports_missing_project_reviewer_skills_without_installing_them(self):
        for harness, (scope, _, _) in LAYOUTS.items():
            with self.subTest(harness=harness), tempfile.TemporaryDirectory() as tmp:
                project = Path(tmp)
                (project / ".git").mkdir()
                skills = project / (".agents" if harness == "codex" else scope) / "skills"
                present = skills / "code-review-excellence/SKILL.md"
                present.parent.mkdir(parents=True)
                present.write_text("user-owned")
                output = self.command(project, "apply", "builds/staff-engineer", "--harness", harness)
                self.assertIn("privacy-engineering", output)
                self.assertNotIn("code-review-excellence", output)
                self.assertFalse((skills / "privacy-engineering").exists())
                self.assertEqual(present.read_text(), "user-owned")

    def test_apply_uses_each_harness_native_entry_and_an_independent_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            (project / ".git").mkdir()
            (project / "AGENTS.md").write_bytes(b"Project rules\r\n")
            (project / "CLAUDE.md").write_bytes(b"Repository Claude rules\n")
            previous = snapshot(project)
            installed_paths = set()
            for harness, (scope, entry, reviewer) in LAYOUTS.items():
                with self.subTest(harness=harness):
                    self.command(project, "apply", "builds/staff-engineer", "--harness", harness)
                    files = snapshot(project)
                    guides = {f"{scope}/harness-lab/{name}" for name in GUIDES}
                    receipt_path = f"{scope}/harness-lab/setup.json"
                    added = files.keys() - previous.keys()
                    self.assertTrue({entry, receipt_path, reviewer, *guides} <= added)
                    self.assertTrue(all(path.startswith(f"{scope}/") or path == entry for path in added))
                    self.assertTrue(installed_paths.isdisjoint(added))
                    self.assertEqual({name: files[name] for name in previous}, previous)
                    receipt = json.loads(files[receipt_path])
                    self.assertEqual(receipt["harness"], harness)
                    for path in (reviewer, *guides):
                        self.assertEqual(receipt["files"][path], hashlib.sha256(files[path]).hexdigest())
                    if harness == "codex":
                        instructions = tomllib.loads(files[entry].decode())["developer_instructions"]
                        self.assertTrue(all(path in instructions for path in guides))
                    elif harness == "opencode":
                        self.assertTrue(guides <= set(json.loads(files[entry])["instructions"]))
                    else:
                        self.assertTrue(all(path.encode() in files[entry] for path in guides))
                    installed_paths.update(added)
                    previous = files

    def test_repeated_install_and_uninstall_leave_other_harnesses_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            (project / ".git").mkdir()
            (project / "AGENTS.md").write_text("Project rules\n")
            original = snapshot(project)
            for harness in ("opencode", "claude-code", "hermes"):
                self.command(project, "apply", "builds/staff-engineer", "--harness", harness)
            other_harnesses = snapshot(project)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            installed = snapshot(project)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            self.assertEqual(snapshot(project), installed)
            self.command(project, "uninstall", "codex")
            self.assertEqual(snapshot(project), other_harnesses)
            self.command(project, "uninstall", "codex")
            self.assertEqual(snapshot(project), other_harnesses)
            for harness in ("hermes", "claude-code", "opencode"):
                self.command(project, "uninstall", harness)
            self.assertEqual(snapshot(project), original)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            self.assertEqual(snapshot(project), {**original, **{
                path: data for path, data in installed.items() if path.startswith(".codex/")
            }})

    def test_uninstall_preserves_preexisting_and_edited_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            existing = project / ".codex/agents/staff-code-reviewer.toml"
            existing.parent.mkdir(parents=True)
            content = (Path(__file__).resolve().parents[1] / "builds/staff-engineer/codex/staff-code-reviewer.toml").read_bytes()
            existing.write_bytes(content)
            config = project / ".codex/config.toml"
            config.write_bytes(b"# User settings\r\n[features]\r\nmulti_agent = true\r\n")
            original = snapshot(project)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            edited = project / ".codex/agents/ml-release-reviewer.toml"
            edited.write_bytes(b"# Local reviewer changes\n")
            incomplete = project / ".codex/agents/production-investigator.toml"
            incomplete.unlink()
            result = self.command(project, "uninstall", "codex")
            self.assertIn("ml-release-reviewer.toml", result)
            self.assertEqual(snapshot(project), {**original,
                             ".codex/agents/ml-release-reviewer.toml": b"# Local reviewer changes\n"})

    def test_install_conflict_writes_no_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            edited = project / ".codex/agents/staff-code-reviewer.toml"
            edited.parent.mkdir(parents=True)
            edited.write_text("# My own reviewer\n")
            before = snapshot(project)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex", status=1)
            self.assertEqual(snapshot(project), before)

    def test_uninstall_rejects_receipt_that_claims_an_unrelated_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            local = project / "notes.md"
            local.write_bytes(b"user-owned data")
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            receipt = project / ".codex/harness-lab/setup.json"
            record = json.loads(receipt.read_bytes())
            record["files"]["notes.md"] = hashlib.sha256(local.read_bytes()).hexdigest()
            receipt.write_text(json.dumps(record))
            before = snapshot(project)
            self.command(project, "uninstall", "codex", status=1)
            self.assertEqual(snapshot(project), before)


    def test_hermes_setup_leaves_context_discovery_to_the_project(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            (project / ".git").mkdir()
            (project / "AGENTS.md").write_text("Existing Hermes fallback guidance.")
            original = snapshot(project)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "hermes")
            self.assertFalse((project / ".hermes.md").exists())
            self.assertFalse((project / "HERMES.md").exists())
            skill = project / ".hermes/skills/harness-lab-project-guidance/SKILL.md"
            self.assertIn(b"name: harness-lab-project-guidance", skill.read_bytes())
            self.command(project, "uninstall", "hermes")
            self.assertEqual(snapshot(project), original)

    def test_uninstall_refuses_a_receipt_with_unverified_asset_hashes(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            role = ".codex/agents/staff-code-reviewer.toml"
            original = (project / role).read_bytes()
            (project / role).write_bytes(original + b"\n# Local additions\n")
            receipt = project / ".codex/harness-lab/setup.json"
            record = json.loads(receipt.read_bytes())
            record["harness_manifest_sha256"] = "0" * 64
            record["files"][role] = hashlib.sha256((project / role).read_bytes()).hexdigest()
            receipt.write_text(json.dumps(record))
            before = snapshot(project)
            self.command(project, "uninstall", "codex", status=1)
            self.assertEqual(snapshot(project), before)

    def test_install_can_resume_with_ownership_after_an_interruption(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            config = project.resolve() / ".codex/config.toml"
            original = snapshot(project)

            def interrupted_write(path, content):
                if path == config:
                    raise SystemExit(90)
                _atomic_write(path, content)

            # An abrupt stop may leave the already-written guide and role files on disk.
            with patch("harness_lab.setup._atomic_write", side_effect=interrupted_write):
                self.command(project, "apply", "builds/staff-engineer", "--harness", "codex", status=90)
            self.assertTrue((project / ".codex/agents/staff-code-reviewer.toml").is_file())
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            self.command(project, "uninstall", "codex")
            self.assertEqual(snapshot(project), original)

    def test_opencode_round_trip_preserves_existing_jsonc_and_instructions(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            config = project / ".opencode/opencode.json"
            config.parent.mkdir()
            config.write_bytes(
                b'{\r\n  // Project configuration\r\n  "instructions": ["rules/local.md",],'
                b'\r\n  "model": "provider/model",\r\n}\r\n'
            )
            before = snapshot(project)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "opencode")
            provided = config.read_bytes()
            self.assertIn(b'"rules/local.md"', provided)
            self.assertIn(b'".opencode/harness-lab/JUDGMENT.md"', provided)
            self.assertIn(b"// Project configuration", provided)
            self.command(project, "uninstall", "opencode")
            self.assertEqual(snapshot(project), before)

    def test_retained_native_instructions_keep_their_guides(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            config = project / ".codex/config.toml"
            managed = config.read_bytes()
            edited = managed.replace(b"for engineering judgment", b"before proposing a change")
            config.write_bytes(edited)
            result = self.command(project, "uninstall", "codex", status=1)
            self.assertIn(".codex/config.toml", result)
            self.assertEqual(config.read_bytes(), edited)
            remaining = snapshot(project)
            self.assertEqual(set(remaining), {
                ".codex/config.toml", ".codex/harness-lab/setup.json",
                *(f".codex/harness-lab/{name}" for name in GUIDES),
            })
            self.command(project, "uninstall", "codex", status=1)
            self.assertEqual(snapshot(project), remaining)
            config.write_bytes(managed)
            self.command(project, "uninstall", "codex")
            self.assertEqual(snapshot(project), {})

    def test_uninstall_keeps_codex_guides_when_marker_comments_are_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            config = project / ".codex/config.toml"
            managed = config.read_bytes()
            unmarked = b"".join(line for line in managed.splitlines(keepends=True)
                                if not line.startswith(b"# harness-lab:"))
            config.write_bytes(unmarked)
            self.command(project, "uninstall", "codex", status=1)
            self.assertEqual(config.read_bytes(), unmarked)
            self.assertTrue((project / ".codex/harness-lab/JUDGMENT.md").is_file())
            self.assertTrue((project / ".codex/harness-lab/setup.json").is_file())
            config.unlink()
            self.command(project, "uninstall", "codex")
            self.assertEqual(snapshot(project), {})

    def test_uninstall_detaches_guidance_before_removing_referenced_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            config = project.resolve() / ".codex/config.toml"
            config.parent.mkdir()
            config.write_text("# Existing configuration\n")
            original = snapshot(project)
            self.command(project, "apply", "builds/staff-engineer", "--harness", "codex")
            installed = snapshot(project)

            def failed_write(path, content):
                if path == config:
                    raise OSError("Config temporarily unavailable")
                _atomic_write(path, content)

            with patch("harness_lab.setup._atomic_write", side_effect=failed_write):
                self.command(project, "uninstall", "codex", status=1)
            self.assertEqual(snapshot(project), installed)
            self.command(project, "uninstall", "codex")
            self.assertEqual(snapshot(project), original)

    def test_legacy_uninstall_requires_opt_in_and_keeps_other_legacy_setup(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            codex = ".codex/agents/staff-code-reviewer.toml"
            opencode = ".opencode/agents/staff-code-reviewer.md"
            shared = ".agent-setup/JUDGMENT.md"
            assets = {codex: b"Legacy Codex agent", opencode: b"Legacy OpenCode agent",
                      shared: b"Legacy guide"}
            for name, content in assets.items():
                target = project / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            block = (b"<!-- harness-lab:begin -->\nRead the legacy guide.\n"
                     b"<!-- harness-lab:end -->\n")
            original = b"# Local project instructions\n\n"
            instructions = project / "AGENTS.md"
            instructions.write_bytes(original + block)
            receipt = project / ".harness-lab/setup.json"
            receipt.parent.mkdir()
            receipt.write_text(json.dumps({
                "schema_version": 1,
                "harnesses": {
                    harness: {
                        "harness": harness,
                        "instructions": "AGENTS.md",
                        "guidance_sha256": hashlib.sha256(block).hexdigest(),
                        "files": {name: hashlib.sha256(assets[name]).hexdigest()
                                  for name in (reviewer, shared)},
                    }
                    for harness, reviewer in (("codex", codex), ("opencode", opencode))
                },
            }))
            before = snapshot(project)
            self.command(project, "uninstall", "codex", status=1)
            self.assertEqual(snapshot(project), before)
            self.command(project, "uninstall", "codex", "--legacy")
            self.assertEqual(instructions.read_bytes(), original + block)
            self.assertEqual((project / shared).read_bytes(), assets[shared])
            self.assertEqual((project / opencode).read_bytes(), assets[opencode])
            self.assertFalse((project / codex).exists())
            edited = original + b"Read `.agent-setup/JUDGMENT.md` before proposing a change.\n"
            instructions.write_bytes(edited)
            self.command(project, "uninstall", "opencode", "--legacy", status=1)
            self.assertEqual(instructions.read_bytes(), edited)
            self.assertTrue((project / shared).is_file())
            self.assertTrue(receipt.is_file())
            self.assertFalse((project / opencode).exists())
            instructions.write_bytes(original + block)
            self.command(project, "uninstall", "opencode", "--legacy")
            self.assertEqual(snapshot(project), {"AGENTS.md": original})


if __name__ == "__main__":
    unittest.main()
