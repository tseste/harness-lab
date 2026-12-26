"""Exercise OpenCode against the same pinned tasks as Codex without inference."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from harness_lab.acquisition import cache_root


HOST = r'''
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if args == ["--version"]:
    (Path.home() / "version-probe").touch()
    print("1.2.3")
    sys.exit()
if args[:1] == ["debug"]:
    print("[]")
    sys.exit()
assert args[0] == "run" and "json" in args and "fixture/model" in args
assert not Path("../sentinel").exists()
assert not (Path.home() / ".codex").exists()
assert "CODEX_HOME" not in os.environ
assert "UNRELATED_SECRET" not in os.environ
assert not (Path.home() / "previous").exists()
(Path.home() / "previous").write_text("private")
if Path("expected.json").exists():
    Path("verdict.json").write_text('{"decision":"hold","mismatched_ids":["risk-model"]}')
    for n in (10, 20):
        print(json.dumps({"type":"step_start", "part":{"type":"step-start"}}))
        for call in range(3 if n == 10 else 0):
            print(json.dumps({"type":"tool_use","part":{"type":"tool","tool":"bash","callID":f"call{call}",
                "state":{"status":"completed","input":{"command":"PRIVATE_COMMAND"}}}}))
        print(json.dumps({"type":"step_finish", "part":{"type":"step-finish",
            "reason":"stop" if n == 20 else "tool-calls",
            "tokens":{"total":n+2,"input":n,"output":2,"reasoning":0,"cache":{"read":0,"write":0}}}}))
else:
    assert Path("mlops_bench_contracts/serving_gate.py").exists()
    print(json.dumps({"type":"text","part":{"text":"No usage reported"}}))
'''


@unittest.skipUnless(sys.platform == "linux" and shutil.which("bwrap"), "Requires Linux bubblewrap")
class OpenCodeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / ".git").mkdir()
        (self.project / "sentinel").touch()
        (self.root / "home").mkdir()
        self.binary = self.root / "opencode"
        self.binary.write_text("#!/usr/bin/python3\n" + HOST)
        self.binary.chmod(0o700)

    def invoke(self, task, *extra, endpoint=None):
        env = dict(os.environ, HOME=str(self.root / "home"), HARNESS_LAB_CACHE=str(cache_root()),
                   UNRELATED_SECRET="not-a-provider-key",
                   PATH=str(self.root) + os.pathsep + os.environ["PATH"])
        for name in ("HARNESS_LAB_INFERENCE_URL", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
            env.pop(name, None)
        if endpoint:
            env["HARNESS_LAB_INFERENCE_URL"] = endpoint
        return subprocess.run([sys.executable, "-I", "-m", "harness_lab", "eval", "--harness", "opencode",
                               "--model", "fixture/model", "--task", task, "--repeats", "2",
                               "--agent-version", "1.2.3", *extra], cwd=self.project, env=env,
                              capture_output=True, text=True, timeout=60)

    def records(self, task):
        result = self.invoke(task)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.root / "home/version-probe").exists())
        report, = self.project.glob("*.md")
        self.assertIn("OpenCode", report.read_text())
        self.assertNotIn("PRIVATE_COMMAND", report.read_text())
        data = json.loads(Path(str(report) + ".attempts.json").read_text())
        self.assertNotIn("PRIVATE_COMMAND", json.dumps(data))
        self.assertEqual(data["settings"]["harness"], "opencode")
        self.assertEqual(len(data["attempts"]), 2)
        for row in data["attempts"]:
            self.assertEqual(row["isolation"], "verified")
            self.assertEqual(row["execution_status"], "completed")
        return data["attempts"]

    def test_artifact_grading_and_step_usage(self):
        for row in self.records("release-verification"):
            self.assertEqual(row["status"], "passed")
            self.assertEqual(row["tests"]["f2p"], {"passed": 2, "total": 2})
            self.assertEqual(row["tests"]["p2p"], {"passed": 3, "total": 3})
            self.assertEqual(row["tokens"], 34)
            self.assertEqual(row["tool_calls"], 3)
            self.assertEqual(row["agent_turns"], 2)
            self.assertNotIn("codex_jsonl", row["trace"])
            self.assertEqual(row["trace"]["opencode_jsonl"]["events"]["step_finish"], 2)

    def test_unmodified_code_fails_with_unknown_usage(self):
        for row in self.records("serving"):
            self.assertEqual(row["status"], "failed")
            self.assertIsNone(row["tokens"])
            self.assertTrue(row["failed_checks"])

    def test_endpoint_cannot_silently_run_codex(self):
        result = self.invoke("release-verification", endpoint="http://localhost:1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HARNESS_LAB_INFERENCE_URL", result.stderr)

    def test_error_event_overrides_success_exit_without_leaking_details(self):
        with self.binary.open("a") as script:
            script.write('print(json.dumps({"type":"error","error":{"message":"PRIVATE_ERROR"}}))\n')
        result = self.invoke("release-verification")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        path, = self.project.glob("*.attempts.json")
        self.assertNotIn("PRIVATE_ERROR", path.read_text() + result.stdout + result.stderr)
        for row in json.loads(path.read_text())["attempts"]:
            self.assertEqual(row["execution_status"], "error")
            self.assertNotEqual(row["status"], "passed")

    def test_incomplete_step_does_not_report_partial_total(self):
        with self.binary.open("a") as script:
            script.write('print(json.dumps({"type":"step_start","part":{"type":"step-start"}}))\n')
        for row in self.records("release-verification"):
            self.assertIsNone(row["tokens"])

    def test_undiscovered_skill_is_exploratory(self):
        skill = self.root / "candidate"
        skill.mkdir()
        (skill / "SKILL.md").write_text("---\nname: candidate\ndescription: Test\n---\nTest")
        with self.binary.open("a") as script:
            script.write("""
if Path(".agents/skills/candidate/SKILL.md").is_file():
    Path("candidate-seen").touch()
""")
        result = self.invoke("release-verification", "--change", "skill", str(skill))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.root / "home/version-probe").exists())
        report, = self.project.glob("*.md")
        self.assertIn("exploratory", report.read_text().lower())
        rows = json.loads(Path(str(report) + ".attempts.json").read_text())["attempts"]
        self.assertEqual([row["arm"] for row in rows], ["baseline", "candidate", "candidate", "baseline"])
        self.assertEqual([row["status"] for row in rows], ["passed"] * 4)
        self.assertEqual([row["files_touched"] for row in rows], [1, 2, 2, 1])
        self.assertFalse((self.project / ".agents").exists())

    def test_only_everyday_sees_user_config_and_project_guidance(self):
        auth = self.root / "home/.local/share/opencode/auth.json"
        auth.parent.mkdir(parents=True)
        auth.write_text(json.dumps({"fixture": {"key": "selected"}, "other": {"key": "unrelated"}}))
        config = self.root / "home/.config/opencode/opencode.json"
        config.parent.mkdir(parents=True)
        (self.project / "opencode.jsonc").write_text('// {env:UNRELATED_SECRET}\n{}')
        config.write_text('{"theme":"system"}')
        guide = self.project / "AGENTS.md"
        guide.write_text("Everyday instructions")
        for profile in ("everyday", "clean"):
            with self.subTest(profile=profile):
                probe = f"""
auth = json.loads((Path.home() / ".local/share/opencode/auth.json").read_text())
assert list(auth) == ["fixture"] and auth["fixture"]["key"] == "selected"
visible = {profile == 'everyday'}
assert (Path.home() / ".config/opencode/opencode.json").exists() == visible
assert any((p / 'AGENTS.md').exists() for p in Path.cwd().parents) == visible
"""
                self.binary.write_text("#!/usr/bin/python3\n" + HOST + probe)
                result = self.invoke("release-verification", "--profile", profile)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(config.read_text(), '{"theme":"system"}')
                self.assertEqual(guide.read_text(), "Everyday instructions")
                self.assertIn("other", json.loads(auth.read_text()))


class OpenCodePlanningTests(unittest.TestCase):
    def test_setup_and_preview_work_without_an_installed_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            env = dict(os.environ, PATH="", HOME=tmp, HARNESS_LAB_CACHE=str(root / "cache"),
                       HARNESS_LAB_OFFLINE="1")
            env.pop("HARNESS_LAB_INFERENCE_URL", None)

            def run(*args):
                result = subprocess.run([sys.executable, "-I", "-m", "harness_lab", *args],
                                        cwd=project, env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout

            self.assertIn("eval --harness opencode --dry-run", run("setup", "opencode"))
            plans = [json.loads(run("eval", "--harness", host, "--perspective", "ml", "--dry-run"))
                     for host in ("opencode", "codex")]
            self.assertEqual(*plans)
            self.assertEqual(list(project.iterdir()), [])


class OpenCodeTelemetryTests(unittest.TestCase):
    def usage(self, *parts):
        from harness_lab.opencode_telemetry import read_usage
        with tempfile.TemporaryDirectory() as tmp:
            events = Path(tmp) / "events.jsonl"
            events.write_text("".join(json.dumps({"type": kind, "part": part}) + "\n" for kind, part in parts))
            return read_usage(events)

    def test_normalized_counts_include_cache_and_reasoning_once(self):
        tool = ("tool_use", {"type": "tool", "callID": "a", "state": {"status": "completed"}})
        finish = ("step_finish", {"type": "step-finish", "id": "p1", "reason": "stop", "cost": 0.1,
                                  "tokens": {"input": 10, "output": 5, "reasoning": 3,
                                             "cache": {"read": 4, "write": 2}, "total": 24}})
        usage = self.usage(("step_start", {"type": "step-start"}), tool, tool, finish, finish)
        self.assertEqual(usage["tool_calls"], 1)
        self.assertEqual(usage["agent_turns"], 1)
        self.assertEqual(usage["tokens"], 24)
        self.assertEqual(usage["input_tokens"], 16)
        self.assertEqual(usage["cached_input_tokens"], 4)
        self.assertEqual(usage["output_tokens"], 8)
        self.assertEqual(usage["cost_usd"], 0.1)

    def test_total_without_breakdown_does_not_invent_zeroes(self):
        usage = self.usage(("step_start", {"type": "step-start"}),
                           ("step_finish", {"type": "step-finish", "reason": "stop", "cost": 0,
                                            "tokens": {"total": 24}}))
        self.assertEqual(usage["tokens"], 24)
        for key in ("input_tokens", "cached_input_tokens", "output_tokens", "cost_usd"):
            self.assertIsNone(usage[key])
