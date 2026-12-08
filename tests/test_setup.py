import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from harness_lab.setup import BEGIN, END, HARNESSES, STATE, _relative, apply_setup, published_root


LEGACY_CLAUDE_GUIDANCE = (
    b"<!-- harness-lab:begin -->\n@.agent-setup/JUDGMENT.md\n"
    b"For specialist routing, see `.agent-setup/ROUTING.md`. "
    b"For production ML changes, use `.agent-setup/production-ml-working-agreement.md`.\n"
    b"<!-- harness-lab:end -->\n"
)
LEGACY_HERMES_GUIDANCE = LEGACY_CLAUDE_GUIDANCE.replace(
    b"@.agent-setup/JUDGMENT.md", b"Read `.agent-setup/JUDGMENT.md` for engineering guidance.",
)


class SetupTests(unittest.TestCase):
    def test_windows_manifest_paths_cannot_anchor_alias_or_select_streams(self):
        with patch("harness_lab.setup.Path", PureWindowsPath):
            for value in ("C:/outside", "C:outside", "file:stream", "dir/file:stream",
                          "CON", "dir/NUL.txt", "dir/COM1/file", "dir/name.", "dir/name ",
                          'dir/bad"name', "dir/bad*name", "dir/bad\x01name"):
                with self.subTest(path=value), self.assertRaisesRegex(ValueError, "safe relative"):
                    _relative(value)
            self.assertEqual(_relative(".codex/agents/reviewer.toml"),
                             PureWindowsPath(".codex/agents/reviewer.toml"))
        with patch("harness_lab.setup.Path", PurePosixPath):
            self.assertEqual(_relative("module:variant"), PurePosixPath("module:variant"))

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

    def test_claude_and_hermes_share_existing_claude_guidance_in_both_orders(self):
        for first in ("claude-code", "hermes"):
            second = "hermes" if first == "claude-code" else "claude-code"
            legacy = LEGACY_CLAUDE_GUIDANCE if first == "claude-code" else LEGACY_HERMES_GUIDANCE
            for old_install in (False, True):
                for newline in (b"\n", b"\r\n"):
                    with self.subTest(first=first, old_install=old_install, newline=newline), \
                            tempfile.TemporaryDirectory() as temporary:
                        project = Path(temporary)
                        (project / ".git").mkdir()
                        entry = project / "CLAUDE.md"
                        local = b"Existing local guidance\r\nSecond local line\r\n"
                        suffix = b"\r\nAdditional local guidance\r\n"
                        entry.write_bytes(local)
                        if old_install:
                            with patch("harness_lab.setup._guidance", return_value=legacy):
                                initial = apply_setup(project, first)
                        else:
                            initial = apply_setup(project, first)
                        content = entry.read_bytes()
                        prefix, block = content.split(BEGIN, 1)
                        entry.write_bytes(prefix + (BEGIN + block).replace(b"\n", newline) + suffix)

                        result = apply_setup(project, second)
                        content = entry.read_bytes()
                        self.assertTrue(content.startswith(prefix))
                        self.assertTrue(prefix.startswith(local))
                        self.assertTrue(content.endswith(suffix))
                        block = content[len(prefix):-len(suffix)]
                        normalized = block.replace(b"\r\n", b"\n")
                        self.assertEqual(block, normalized.replace(b"\n", newline))
                        self.assertIn(b"@.agent-setup/JUDGMENT.md\n", normalized)
                        self.assertIn(b"When the import above is shown as literal text, read ", normalized)
                        self.assertEqual(content.count(BEGIN), 1)
                        self.assertEqual(content.count(END), 1)
                        self.assertEqual(result["instructions"], "CLAUDE.md")
                        self.assertFalse((project / "AGENTS.md").exists())
                        self.assertFalse((project / ".hermes.md").exists())
                        installed = json.loads((project / STATE).read_bytes())["harnesses"]
                        digest = hashlib.sha256(normalized).hexdigest()
                        self.assertEqual(installed[first], {**initial, "guidance_sha256": digest})
                        self.assertEqual(installed[second], result)
                        self.assertEqual(result["guidance_sha256"], digest)
                        before = {path.relative_to(project): path.read_bytes()
                                  for path in project.rglob("*") if path.is_file()}
                        for harness in (first, second, first, second):
                            self.assertEqual(apply_setup(project, harness), installed[harness])
                        after = {path.relative_to(project): path.read_bytes()
                                 for path in project.rglob("*") if path.is_file()}
                        self.assertEqual(before, after)

    def test_shared_claude_guidance_rejects_edits_even_to_an_unrecorded_legacy_block(self):
        for changed in (LEGACY_CLAUDE_GUIDANCE, LEGACY_HERMES_GUIDANCE,
                        LEGACY_CLAUDE_GUIDANCE.replace(b"JUDGMENT", b"LOCAL")):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as temporary:
                project = Path(temporary)
                (project / ".git").mkdir()
                apply_setup(project, "claude-code")
                entry = project / "CLAUDE.md"
                entry.write_bytes(changed)
                before = {path.relative_to(project): path.read_bytes()
                          for path in project.rglob("*") if path.is_file()}
                with self.assertRaisesRegex(ValueError, "managed guidance differs"):
                    apply_setup(project, "hermes")
                after = {path.relative_to(project): path.read_bytes()
                         for path in project.rglob("*") if path.is_file()}
                self.assertEqual(before, after)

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
            try:
                (project / ".codex").symlink_to(other, target_is_directory=True)
            except OSError as error:
                if os.name == "nt" and getattr(error, "winerror", None) == 1314:
                    self.skipTest("Creating Windows symlinks requires Developer Mode or privileges")
                raise
            with self.assertRaisesRegex(ValueError, "linked setup path"):
                apply_setup(project, "codex")
            self.assertEqual(list(Path(other).iterdir()), [])
            self.assertFalse((project / STATE).exists())

    def test_windows_reparse_destinations_are_rejected_before_writes(self):
        for harness, target in (("codex", ".codex"), ("codex", ".agent-setup"),
                                ("codex", ".harness-lab"), ("codex", "AGENTS.md"),
                                ("hermes", ".hermes.md")):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                # apply_setup resolves the root, including Windows TEMP's 8.3 aliases.
                project = Path(temporary).resolve()
                (project / ".git").mkdir()
                linked = project / target
                if target == "AGENTS.md":
                    linked.write_bytes(b"Existing guidance\r\n")
                else:
                    linked.mkdir()
                original_lstat = Path.lstat

                def reparse_lstat(path, *args, **kwargs):
                    info = original_lstat(path, *args, **kwargs)
                    if path == linked:
                        return SimpleNamespace(st_mode=info.st_mode,
                                               st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                    return info

                with patch.object(Path, "lstat", reparse_lstat):
                    with self.assertRaisesRegex(ValueError, "linked setup path"):
                        apply_setup(project, harness)
                self.assertFalse((project / STATE).exists())
                self.assertFalse((project / ".agent-setup/JUDGMENT.md").exists())
                if linked.is_file():
                    self.assertEqual(linked.read_bytes(), b"Existing guidance\r\n")
                else:
                    self.assertEqual(list(linked.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows junctions require Windows")
    def test_windows_junction_is_rejected_before_writes(self):
        with tempfile.TemporaryDirectory() as temporary, tempfile.TemporaryDirectory() as other:
            project = Path(temporary)
            subprocess.run(["cmd", "/c", "mklink", "/J", str(project / ".codex"), other],
                           check=True, capture_output=True)
            with self.assertRaisesRegex(ValueError, "linked setup path"):
                apply_setup(project, "codex")
            self.assertEqual(list(Path(other).iterdir()), [])
            self.assertFalse((project / STATE).exists())

    @unittest.skipUnless(shutil.which("git"), "Git is required for checkout conversion")
    def test_autocrlf_checkout_preserves_hashed_assets_and_project_guidance(self):
        source = Path(__file__).resolve().parents[1]
        if not (source / ".git").exists():
            self.skipTest("Checkout conversion requires the source Git checkout")
        indexed = subprocess.check_output(
            ["git", "ls-files", "-z", "--", "setups", "README.md"], cwd=source,
        ).decode().split("\0")[:-1]
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary) / "checkout"
            checkout.mkdir()
            subprocess.run(["git", "-c", "core.autocrlf=true", "checkout-index",
                            f"--prefix={checkout.as_posix()}/", "--", *indexed], cwd=source, check=True)
            self.assertIn(b"\r\n", (checkout / "README.md").read_bytes())
            assets = [name for name in indexed if name.startswith("setups/")]
            expected = subprocess.check_output(
                ["git", "ls-files", "--stage", "--", *assets], cwd=source,
            ).decode().splitlines()
            expected_hashes = [line.split()[1] for line in expected]
            actual_hashes = subprocess.check_output(
                ["git", "hash-object", "--no-filters", "--", *(str(checkout / name) for name in assets)],
                cwd=source,
            ).decode().splitlines()
            self.assertEqual(actual_hashes, expected_hashes)
            for harness in HARNESSES:
                project = Path(temporary) / harness
                project.mkdir()
                (project / ".git").mkdir()
                instructions = project / ("CLAUDE.md" if harness == "claude-code" else "AGENTS.md")
                original = b"Existing local guidance\r\nSecond line\r\n"
                instructions.write_bytes(original)
                manifest = checkout / "setups/manifest.json"
                first = apply_setup(project, harness, manifest_path=manifest)
                self.assertTrue(instructions.read_bytes().startswith(original))
                before = instructions.read_bytes()
                self.assertEqual(apply_setup(project, harness, manifest_path=manifest), first)
                self.assertEqual(instructions.read_bytes(), before)
                # Git's later autocrlf checkout also converts the managed block.
                crlf_checkout = before.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                instructions.write_bytes(crlf_checkout)
                canonical = {relative: (project / relative).read_bytes() for relative in first["files"]}
                for relative, content in canonical.items():
                    (project / relative).write_bytes(content.replace(b"\n", b"\r\n"))
                self.assertEqual(apply_setup(project, harness, manifest_path=manifest), first)
                self.assertEqual(instructions.read_bytes(), crlf_checkout)
                self.assertTrue(instructions.read_bytes().startswith(original))
                for relative, content in canonical.items():
                    self.assertEqual((project / relative).read_bytes(), content)
                    self.assertEqual(hashlib.sha256(content).hexdigest(), first["files"][relative])

    def test_checkout_equivalence_rejects_binary_changes_and_other_file_types(self):
        with tempfile.TemporaryDirectory() as temporary, tempfile.TemporaryDirectory() as bundle:
            project, root = Path(temporary), Path(bundle)
            shutil.copytree(published_root() / "setups", root / "setups")
            manifest_path = root / "setups/manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            shared = manifest["shared_files"][0]
            shared["target"] = ".agent-setup/JUDGMENT.bin"
            manifest_path.write_text(json.dumps(manifest))
            apply_setup(project, "codex", manifest_path=manifest_path)
            binary = project / shared["target"]
            original = binary.read_bytes()
            binary.write_bytes(original.replace(b"\n", b"\r\n"))
            with self.assertRaisesRegex(ValueError, "Existing files differ"):
                apply_setup(project, "codex", manifest_path=manifest_path)
            binary.write_bytes(original)
            text = project / ".agent-setup/ROUTING.md"
            changed = b"\0" + text.read_bytes().replace(b"\n", b"\r\n")
            text.write_bytes(changed)
            with self.assertRaisesRegex(ValueError, "Existing files differ"):
                apply_setup(project, "codex", manifest_path=manifest_path)
            self.assertEqual(text.read_bytes(), changed)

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
            installed = apply_setup(project, "codex")
            for relative in installed["files"]:
                file = project / relative
                file.write_bytes(file.read_bytes().replace(b"\n", b"\r\n"))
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
