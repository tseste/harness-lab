"""Probe the filesystem from the same CLI used for discovery and execution."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from harness_lab.acquisition import cache_root
from harness_lab.evaluation import task_source


PROBE = r'''
import json, os, sys
from pathlib import Path
if sys.argv[1:] == ["--version"]:
    print("codex-cli 1.0")
    sys.exit()
cwd = Path.cwd()
profile = Path(os.environ["CODEX_HOME"])
assert (cwd / "expected.json").is_file()
assert not any(Path(path).exists() for path in FORBIDDEN), "host data visible"
assert not any(cwd.parent.glob("*/sibling-secret")), "sibling visible"
assert not (profile / "previous-session").exists()
assert not (Path.home() / "previous-home").exists()
assert not os.getenv("HARNESS_TEST_SECRET")
assert (profile / "skills/ambient/SKILL.md").is_file() == EVERYDAY
assert any((p / "AGENTS.md").exists() for p in cwd.parents) == EVERYDAY
assert any((p / ".codex/harness-lab/JUDGMENT.md").is_file() for p in cwd.parents) == EVERYDAY
if sys.argv[1] == "debug":
    print("[]")
elif sys.argv[1] == "app-server":
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" in msg:
            data = [{"cwd": str(cwd), "skills": [], "errors": []}] if msg["method"] == "skills/list" else []
            print(json.dumps({"id": msg["id"], "result": {"data": data}}), flush=True)
elif sys.argv[1] == "exec":
    (profile / "previous-session").write_text("private")
    (Path.home() / "previous-home").write_text("private")
    (cwd / "sibling-secret").write_text("private")
    (cwd / "verdict.json").write_text(json.dumps({"decision":"hold","mismatched_ids":["risk-model"]}))
'''


@unittest.skipUnless(shutil.which("bwrap"), "Requires Linux bubblewrap")
class IsolationTests(unittest.TestCase):
    def test_cached_verifiers_cannot_enter_the_everyday_skills_snapshot(self):
        from harness_lab.native_isolation import NativeContext, file_hash

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            cache = home / ".agents/skills/cache"
            cache.mkdir(parents=True)
            (cache / "reference-secret").write_text("oracle")
            binary = root / "codex"
            binary.write_text("fixture")
            settings = {"profile": "everyday", "agent_binary_sha256": file_hash(binary)}
            assets = root / "assets"
            assets.mkdir()
            with patch.dict(os.environ, HOME=str(home), CODEX_HOME=str(home / ".codex"),
                            HARNESS_LAB_CACHE=str(cache)):
                with self.assertRaisesRegex(ValueError, "(?i)cache"):
                    NativeContext(assets, binary, settings)
            self.assertFalse(list(assets.rglob("reference-secret")))

    @unittest.skipIf(os.name == "nt", "requires POSIX links")
    def test_profile_links_are_frozen_without_following_links_into_cache(self):
        from harness_lab.native_isolation import NativeContext, file_hash

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            profile = home / ".codex"
            (profile / "skills").mkdir(parents=True)
            skill = home / "dotfiles/example"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("frozen")
            guide = home / "dotfiles/guide"
            guide.write_text("instructions")
            (profile / "AGENTS.md").symlink_to(guide)
            (profile / "skills/example").symlink_to(skill)
            (profile / "config.toml").write_text('[mcp_servers.local]\ncommand="/home/alice/private/hidden-server"')
            cache = home / "cache"
            cache.mkdir()
            binary = root / "codex"
            binary.write_text("fixture")
            settings = {"profile": "everyday", "agent_binary_sha256": file_hash(binary)}
            with patch.dict(os.environ, HOME=str(home), CODEX_HOME=str(profile), HARNESS_LAB_CACHE=str(cache)):
                assets = root / "assets"
                assets.mkdir()
                context = NativeContext(assets, binary, settings)
                guide.write_text("changed")
                self.assertEqual((context.profile / "AGENTS.md").read_text(), "instructions")
                self.assertEqual((context.profile / "skills/example/SKILL.md").read_text(), "frozen")
                self.assertFalse(any(f.is_symlink() for f in context.profile.rglob("*")))
                self.assertTrue(settings["profile_warnings"])
                self.assertNotIn("/home/alice", json.dumps(settings))
                (skill / "indirect").symlink_to(cache)
                other = root / "other"
                other.mkdir()
                with self.assertRaisesRegex(ValueError, "(?i)cache"):
                    NativeContext(other, binary, settings)
                (skill / "indirect").unlink()
                for name in (".local/state/harness-lab/evidence", "local-verifier"):
                    protected = home / name
                    protected.mkdir(parents=True)
                    (skill / "indirect").symlink_to(protected)
                    state = root / protected.name
                    state.mkdir()
                    with self.assertRaisesRegex(ValueError, "protected"):
                        NativeContext(state, binary, settings, verifiers=(home / "local-verifier",))
                    (skill / "indirect").unlink()
                (skill / "indirect").symlink_to(skill)
                third = root / "third"
                third.mkdir()
                with self.assertRaisesRegex(ValueError, "--profile clean"):
                    NativeContext(third, binary, settings)

    def test_native_boundaries(self):
        for profile in ("everyday", "clean"):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                project = root / "project"
                (project / ".git").mkdir(parents=True)
                (project / "AGENTS.md").write_text("Context")
                (project / ".codex").mkdir()
                (project / ".codex/config.toml").write_text(
                    'model_provider="fixture"\n[model_providers.fixture]\nenv_key="HARNESS_TEST_SECRET"\n')
                from harness_lab.setup import apply_setup
                apply_setup(project, "codex")
                home = root / "home"
                ambient = home / ".codex/skills/ambient"
                ambient.mkdir(parents=True)
                (ambient / "SKILL.md").write_text("Ambient")
                hidden = [project / "previous.md", project / ".evals/results.json",
                          project / "answer.json", root / "secret", home / ".codex/history.jsonl"]
                for path in hidden:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("hidden")
                hidden += [project / ".codex/harness-lab/setup.json",
                           task_source("release-verification")["verifier"],
                           task_source("serving")["source"] / "oracle",
                           task_source("serving")["local_checks"]]
                cli = root / "codex"
                cli.write_text(f"#!/usr/bin/python3\nFORBIDDEN={list(map(str, hidden))!r}\n"
                               f"EVERYDAY={profile == 'everyday'}\n" + PROBE)
                cli.chmod(0o700)
                env = dict(os.environ, HARNESS_LAB_CACHE=str(cache_root()), HOME=str(home), CODEX_HOME=str(home / ".codex"),
                           PATH=str(root) + os.pathsep + os.environ["PATH"], HARNESS_TEST_SECRET="hidden")
                env.pop("HARNESS_LAB_INFERENCE_URL", None)
                run = subprocess.run([sys.executable, "-I", "-m", "harness_lab", "eval",
                                      "--harness", "codex", "--profile", profile, "--task", "release-verification",
                                      "--model", "fixture", "--repeats", "2", "--output", "report.md"],
                                     env=env, cwd=project, text=True, capture_output=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
                records = json.loads((project / "report.md.attempts.json").read_text())
                self.assertEqual(records["settings"]["profile"], profile)
                self.assertEqual(len(records["settings"]["agent_binary_sha256"]), 64)
                self.assertEqual(len(records["settings"]["context_sha256"]), 64)
                self.assertIn("grader_identity", records["settings"])
                self.assertEqual(len(records["attempts"]), 2)
                for row in records["attempts"]:
                    self.assertEqual(row["status"], "passed")
                    self.assertEqual(row["isolation"], "verified")
                    self.assertEqual(row["observed"]["Prompt skills"], [])
                    self.assertEqual(row["observed"]["Discovered skills"], [])
                self.assertFalse((home / ".codex/previous-session").exists())
                self.assertIn(profile, (project / "report.md").read_text())
