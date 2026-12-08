import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from harness_lab.setup import HARNESSES, STATE, apply_setup, published_root


class SetupTests(unittest.TestCase):
    def test_all_harnesses_preserve_instructions_and_repeat_exactly(self):
        for harness in HARNESSES:
            with self.subTest(harness=harness), tempfile.TemporaryDirectory() as temporary:
                project = Path(temporary)
                (project / ".git").mkdir()
                entry = project / ("CLAUDE.md" if harness == "claude-code" else "AGENTS.md")
                original = b"Existing local guidance\r\n"
                entry.write_bytes(original)
                first = apply_setup(project, harness)
                before = {path.relative_to(project): path.read_bytes() for path in project.rglob("*") if path.is_file()}
                self.assertTrue(entry.read_bytes().startswith(original))
                self.assertEqual(apply_setup(project, harness), first)
                after = {path.relative_to(project): path.read_bytes() for path in project.rglob("*") if path.is_file()}
                self.assertEqual(before, after)
                self.assertEqual(json.loads((project / STATE).read_bytes())["harnesses"][harness], first)

    def test_conflict_prevents_partial_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            file = project / ".codex/agents/staff-code-reviewer.toml"
            file.parent.mkdir(parents=True)
            file.write_bytes(b"my private configuration")
            with self.assertRaisesRegex(ValueError, "Existing files differ"):
                apply_setup(project, "codex")
            self.assertEqual(file.read_bytes(), b"my private configuration")
            self.assertFalse((project / ".agent-setup").exists())
            self.assertFalse((project / STATE).exists())

    def test_local_changes_are_preserved_on_repeat(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            result = apply_setup(project, "codex")
            file = project / next(iter(result["files"]))
            file.write_bytes(b"local edits")
            with self.assertRaisesRegex(ValueError, "Existing files differ"):
                apply_setup(project, "codex")
            self.assertEqual(file.read_bytes(), b"local edits")

    def test_linked_directory_is_rejected_before_writes(self):
        with tempfile.TemporaryDirectory() as temporary, tempfile.TemporaryDirectory() as other:
            project = Path(temporary)
            (project / ".codex").symlink_to(other, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "linked setup path"):
                apply_setup(project, "codex")
            self.assertEqual(list(Path(other).iterdir()), [])
            self.assertFalse((project / STATE).exists())

    def test_modified_managed_guidance_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            apply_setup(project, "codex")
            entry = project / "AGENTS.md"
            content = entry.read_bytes().replace(b"engineering guidance", b"my changed guidance")
            entry.write_bytes(content)
            with self.assertRaisesRegex(ValueError, "managed guidance differs"):
                apply_setup(project, "codex")
            self.assertEqual(entry.read_bytes(), content)

    def test_unmodified_managed_files_upgrade_across_harnesses(self):
        with tempfile.TemporaryDirectory() as temporary, tempfile.TemporaryDirectory() as bundle:
            project, root = Path(temporary), Path(bundle)
            source = published_root()
            shutil.copytree(source / "setups", root / "setups")
            shutil.copytree(source / "agent-stack", root / "agent-stack")
            shutil.copyfile(source / "production-ml-working-agreement.md", root / "production-ml-working-agreement.md")
            apply_setup(project, "codex")
            manifest_path = root / "setups/manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            shared = manifest["shared_files"][0]
            content = (root / shared["source"]).read_bytes() + b"\nPublished revision.\n"
            (root / shared["source"]).write_bytes(content)
            shared["sha256"] = hashlib.sha256(content).hexdigest()
            manifest["release"] = "v0.2.0"
            manifest_path.write_text(json.dumps(manifest))
            apply_setup(project, "claude-code", manifest_path=manifest_path)
            apply_setup(project, "opencode", manifest_path=manifest_path)
            self.assertEqual((project / shared["target"]).read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
