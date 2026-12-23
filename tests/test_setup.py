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

from harness_lab.setup import HARNESSES, _checkout_text_variant, _relative, apply_setup, published_root, uninstall_setup


SETUP_DIRS = {"codex": ".codex/harness-lab", "claude-code": ".claude/harness-lab",
              "opencode": ".opencode/harness-lab", "hermes": ".hermes/harness-lab"}


def edit_host_manifest(root, harness, edit):
    manifest_path = root / "setups/manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    entry = manifest["harnesses"][harness]
    host_path = root / entry["manifest"]
    host = json.loads(host_path.read_bytes())
    edit(manifest, host)
    host_path.write_text(json.dumps(host))
    entry["sha256"] = hashlib.sha256(host_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    return manifest_path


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
                self.assertEqual(json.loads((project / SETUP_DIRS[harness] / "setup.json").read_bytes()), first)

    def test_conflict_prevents_partial_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            file = project / ".codex/agents/staff-code-reviewer.toml"
            file.parent.mkdir(parents=True)
            file.write_bytes(b"my private configuration")
            with self.assertRaisesRegex(ValueError, "Existing files differ"):
                apply_setup(project, "codex")
            self.assertEqual(file.read_bytes(), b"my private configuration")
            self.assertFalse((project / ".codex/harness-lab").exists())
            self.assertFalse((project / ".codex/harness-lab/setup.json").exists())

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
            self.assertFalse((project / ".codex/harness-lab/setup.json").exists())

    def test_windows_reparse_destinations_are_rejected_before_writes(self):
        for harness, target in (("codex", ".codex"), ("codex", ".codex/agents"),
                                ("codex", ".codex/harness-lab"), ("codex", ".codex/config.toml"),
                                ("hermes", ".hermes/skills/harness-lab-project-guidance/SKILL.md")):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                # apply_setup resolves the root, including Windows TEMP's 8.3 aliases.
                project = Path(temporary).resolve()
                (project / ".git").mkdir()
                linked = project / target
                if target.endswith((".toml", ".md")):
                    linked.parent.mkdir(parents=True, exist_ok=True)
                    linked.write_bytes(b"# Existing guidance\r\n")
                else:
                    linked.mkdir(parents=True)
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
                self.assertFalse((project / ".codex/harness-lab/setup.json").exists())
                self.assertFalse((project / SETUP_DIRS[harness] / "JUDGMENT.md").exists())
                if linked.is_file():
                    self.assertEqual(linked.read_bytes(), b"# Existing guidance\r\n")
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
            self.assertFalse((project / ".codex/harness-lab/setup.json").exists())

    @unittest.skipUnless(shutil.which("git"), "Git is required for checkout conversion")
    def test_autocrlf_checkout_preserves_hashed_assets_and_project_guidance(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            seed = Path(temporary) / "seed"
            shutil.copytree(source / "setups", seed / "setups", ignore=shutil.ignore_patterns("__pycache__"))
            for name in (".gitattributes", "README.md"):
                shutil.copyfile(source / name, seed / name)
            subprocess.run(["git", "init", "--quiet"], cwd=seed, check=True)
            subprocess.run(["git", "-c", "core.autocrlf=false", "add", "--", ".gitattributes", "README.md", "setups"],
                           cwd=seed, check=True)
            indexed = subprocess.check_output(
                ["git", "ls-files", "-z", "--", "setups", "README.md"], cwd=seed,
            ).decode().split("\0")[:-1]
            checkout = Path(temporary) / "checkout"
            checkout.mkdir()
            subprocess.run(["git", "-c", "core.autocrlf=true", "checkout-index",
                            f"--prefix={checkout.as_posix()}/", "--", *indexed], cwd=seed, check=True)
            self.assertIn(b"\r\n", (checkout / "README.md").read_bytes())
            assets = [name for name in indexed if name.startswith("setups/")]
            expected = subprocess.check_output(
                ["git", "ls-files", "--stage", "--", *assets], cwd=seed,
            ).decode().splitlines()
            expected_hashes = [line.split()[1] for line in expected]
            actual_hashes = subprocess.check_output(
                ["git", "hash-object", "--no-filters", "--", *(str(checkout / name) for name in assets)],
                cwd=seed,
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

    def test_checkout_equivalence_rejects_other_file_types(self):
        canonical = b"First line\nSecond line\n"
        converted = b"First line\r\nSecond line\r\n"
        self.assertFalse(_checkout_text_variant(".codex/harness-lab/guide.bin", converted, canonical, set()))

    def test_nul_bearing_guide_is_a_local_edit(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            apply_setup(project, "codex")
            text = project / ".codex/harness-lab/ROUTING.md"
            changed = b"\0" + text.read_bytes().replace(b"\n", b"\r\n")
            text.write_bytes(changed)
            with self.assertRaisesRegex(ValueError, "Existing files differ"):
                apply_setup(project, "codex")
            self.assertEqual(text.read_bytes(), changed)

    def test_modified_managed_guidance_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            apply_setup(project, "codex")
            entry = project / ".codex/config.toml"
            content = entry.read_bytes().replace(b"JUDGMENT.md", b"LOCAL.md")
            entry.write_bytes(content)
            with self.assertRaises(ValueError):
                apply_setup(project, "codex")
            self.assertEqual(entry.read_bytes(), content)

    def revised_setup(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copytree(published_root() / "setups", root / "setups")
        source = root / "setups/JUDGMENT.md"
        revised = source.read_bytes() + b"\nPublished revision.\n"
        source.write_bytes(revised)
        def update_guide(manifest, host):
            digest = hashlib.sha256(revised).hexdigest()
            for entry in [*manifest["guide_files"], *host["files"]]:
                if entry["source"] == "setups/JUDGMENT.md":
                    entry["sha256"] = digest
            manifest["release"] = "v9.9.9"

        for harness in HARNESSES:
            manifest_path = edit_host_manifest(root, harness, update_guide)
        return manifest_path, revised

    def test_upgrading_one_harness_leaves_other_guides_and_receipts_unchanged(self):
        manifest_path, revised = self.revised_setup()
        project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        codex = apply_setup(project, "codex")
        claude = apply_setup(project, "claude-code")
        claude_paths = [*claude["files"], claude["instructions"], ".claude/harness-lab/setup.json"]
        claude_before = {path: (project / path).read_bytes() for path in claude_paths}
        codex_path = project / ".codex/harness-lab/JUDGMENT.md"
        codex_path.write_bytes(codex_path.read_bytes().replace(b"\n", b"\r\n"))
        original = codex_path.read_bytes()
        codex_path.write_bytes(original + b"local")
        with self.assertRaises(ValueError):
            apply_setup(project, "codex", manifest_path=manifest_path)
        self.assertEqual(codex_path.read_bytes(), original + b"local")
        codex_path.write_bytes(original)
        result = apply_setup(project, "codex", manifest_path=manifest_path)
        self.assertNotEqual(codex["release"], result["release"])
        self.assertEqual(codex_path.read_bytes(), revised)
        self.assertEqual({path: (project / path).read_bytes() for path in claude_paths}, claude_before)

    def test_new_release_removes_only_owned_files_from_earlier_setup(self):
        manifest_path, _ = self.revised_setup()
        with tempfile.TemporaryDirectory() as old:
            old_root = Path(old)
            apply_setup(old_root, "codex")
            self.assertTrue(uninstall_setup(old_root, "codex", manifest_path=manifest_path)[0])
            self.assertFalse((old_root / ".codex/harness-lab/JUDGMENT.md").exists())
        with tempfile.TemporaryDirectory() as unowned:
            existing = Path(unowned) / ".codex/harness-lab/JUDGMENT.md"
            existing.parent.mkdir(parents=True)
            existing.write_bytes((published_root() / "setups/JUDGMENT.md").read_bytes())
            initial = existing.read_bytes()
            preexisting = apply_setup(Path(unowned), "codex")
            self.assertNotIn(".codex/harness-lab/JUDGMENT.md", preexisting["owned_files"])
            with self.assertRaisesRegex(ValueError, "Existing files differ"):
                apply_setup(Path(unowned), "codex", manifest_path=manifest_path)
            uninstall_setup(Path(unowned), "codex", manifest_path=manifest_path)
            self.assertEqual(existing.read_bytes(), initial)

    def test_upgrade_rolls_back_if_receipt_write_fails(self):
        manifest_path, revised = self.revised_setup()
        for harness in HARNESSES:
            with self.subTest(harness=harness), tempfile.TemporaryDirectory() as clean:
                fresh = Path(clean)
                (fresh / ".git").mkdir()
                prior = apply_setup(fresh, harness)
                guide = fresh / SETUP_DIRS[harness] / "JUDGMENT.md"
                prior_bytes = guide.read_bytes()
                receipt = guide.parent / "setup.json"
                from harness_lab.setup import _atomic_write

                def interrupt(path, content):
                    if path.name == "setup.json" and path.samefile(receipt) and b"v9.9.9" in content:
                        raise OSError("receipt write failed")
                    return _atomic_write(path, content)

                with patch("harness_lab.setup._atomic_write", side_effect=interrupt):
                    with self.assertRaisesRegex(OSError, "receipt write failed"):
                        apply_setup(fresh, harness, manifest_path=manifest_path)
                self.assertEqual(guide.read_bytes(), prior_bytes)
                self.assertEqual(json.loads(receipt.read_bytes()), prior)
                apply_setup(fresh, harness, manifest_path=manifest_path)
                self.assertEqual(guide.read_bytes(), revised)
                uninstall_setup(fresh, harness, manifest_path=manifest_path)
                self.assertFalse(guide.exists())


if __name__ == "__main__":
    unittest.main()
