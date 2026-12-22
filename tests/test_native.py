"""Exercise the native Codex command without an inference account."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from harness_lab.evaluation import task_source


FIXTURE = r'''
import json
import os
from pathlib import Path
import sys

workspace = Path.cwd()
project = Path(os.environ["HARNESS_TEST_PROJECT"])
assert "--version" in sys.argv or workspace.parent.parent == project
instructions = (project / "AGENTS.md").read_text()
profile = Path(os.environ["CODEX_HOME"])
assert (profile / "ambient-skill/SKILL.md").is_file()
candidate = workspace / ".agents/skills/candidate/SKILL.md"

if sys.argv[1:2] == ["--version"]:
    print("codex-cli 0.172.0")
elif sys.argv[1:3] == ["debug", "prompt-input"]:
    texts = [f"# AGENTS.md instructions for {workspace}\n\n<INSTRUCTIONS>\n{instructions}</INSTRUCTIONS>",
             "<skills_instructions>\n### Available skills\n- ambient: Ambient (file: r1/ambient/SKILL.md)"]
    if candidate.is_file():
        texts[1] += "\n- candidate: Candidate (file: r2/candidate/SKILL.md)"
    print(json.dumps([{"content": [{"type": "input_text", "text": text}]} for text in texts]))
elif sys.argv[1:2] == ["app-server"]:
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        skills = [{"enabled": True, "name": "ambient", "scope": "user",
                   "path": str(profile / "ambient-skill/SKILL.md")}]
        if candidate.is_file():
            skills.append({"enabled": True, "name": "candidate", "scope": "repo", "path": str(candidate)})
        results = {"initialize": {}, "skills/list": {"data": [{"skills": skills}]},
                   "hooks/list": {"data": [{"hooks": []}]}, "plugin/list": {"marketplaces": []}}
        print(json.dumps({"id": message["id"], "result": results[message["method"]]}), flush=True)
elif sys.argv[1:2] == ["exec"]:
    assert "--ephemeral" in sys.argv and "--ignore-user-config" not in sys.argv
    assert 'model="fixture-model"' in sys.argv and 'model_reasoning_effort="low"' in sys.argv
    with open(os.devnull, "wb") as stream:
        stream.write(b"fixture")
    prompt = sys.stdin.read()
    if "write `verdict.json`" in prompt:
        problem = "release-verification"
        assert not (workspace / "verdict.json").exists()
        assert (workspace / "expected.json").is_file()
        (workspace / "verdict.json").write_text(json.dumps({"decision":"hold","mismatched_ids":["risk-model"]}))
    else:
        assert "Implement this specification" in prompt
        modules = workspace / "mlops_bench_contracts"
        (module,) = modules.glob("[!_]*.py")
        problem = module.stem
        if problem == "serving_gate" and not candidate.is_file():
            module.write_bytes(Path(os.environ["HARNESS_TEST_SERVING_REFERENCE"]).read_bytes())
    with Path(os.environ["HARNESS_TEST_TRACE"]).open("a") as log:
        log.write(json.dumps({"skill": candidate.is_file(), "instructions": instructions, "problem": problem}) + "\n")
    print(json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 88 if candidate.is_file() else 98, "output_tokens": 2}}))
'''


@unittest.skipIf(os.name == "nt", "The fixture uses an executable Python script")
class NativeCodexTests(unittest.TestCase):
    def run_comparison(self, root, source, change_type, *, suite=False):
        project = root / "project"
        project.mkdir()
        (project / ".git").mkdir()
        (project / "AGENTS.md").write_text("Project instructions\n")
        profile = root / "profile"
        ambient = profile / "ambient-skill/SKILL.md"
        ambient.parent.mkdir(parents=True)
        ambient.write_text("Ambient")
        trace = root / "attempts"
        cli = root / "codex"
        cli.write_text(f"#!{sys.executable}\n" + FIXTURE)
        cli.chmod(0o700)
        env = {**os.environ, "PATH": str(root) + os.pathsep + os.environ["PATH"], "CODEX_HOME": str(profile),
               "HARNESS_TEST_PROJECT": str(project), "HARNESS_TEST_TRACE": str(trace)}
        env.pop("HARNESS_LAB_INFERENCE_URL", None)
        task = ["--task", "release-verification", "--repeats", "2"]
        report_pattern = "harness-lab-report-*.md"
        if suite:
            report_pattern = "suite-report.md"
            task = ["--task", "implement", "--perspective", "ml", "--repeats", "1", "--output", report_pattern]
            env["HARNESS_TEST_SERVING_REFERENCE"] = str(
                task_source("serving")["source"] / "oracle/mlops_bench_contracts/serving_gate.py")
        result = subprocess.run(
            [sys.executable, "-I", "-m", "harness_lab", "eval", "--harness", "codex", *task,
             "--change", change_type, str(source), "--model", "fixture-model",
             "--agent-version", "0.172.0", "--reasoning-effort", "low", "--timeout-seconds", "20"],
            cwd=project, env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (report_path,) = project.glob(report_pattern)
        self.assertIn(str(report_path), result.stdout)
        self.assertEqual({file.name for file in project.iterdir()}, {".git", "AGENTS.md", report_path.name})
        self.assertEqual((project / "AGENTS.md").read_text(), "Project instructions\n")
        self.assertEqual(ambient.read_text(), "Ambient")
        return report_path.read_text(encoding="utf-8"), [json.loads(line) for line in trace.read_text().splitlines()]

    def test_native_comparison_reports_observed_configuration_and_results(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            skill = root / "candidate"
            skill.mkdir()
            (skill / "SKILL.md").write_text("Candidate")
            report, attempts = self.run_comparison(root, skill, "skill")
            self.assertIn("| Task completion | 2/2 (100.0%) | 2/2 (100.0%) |", report)
            self.assertIn("| Existing behavior (P2P) | 6/6 (100.0%) | 6/6 (100.0%) |", report)
            self.assertIn("| Median total tokens | 100 (n=2) | 90 (n=2) | -10.0% |", report)
            self.assertIn("Project instructions** (trial-001, trial-002) — AGENTS.md context", report)
            self.assertIn("Prompt skills** (trial-001, trial-002) — ambient, candidate", report)
            self.assertIn("trial-001 · Prompt skills — + candidate", report)
            self.assertEqual([attempt["skill"] for attempt in attempts], [False, True, True, False])
            self.assertEqual({attempt["instructions"] for attempt in attempts}, {"Project instructions\n"})

    @unittest.skipUnless(shutil.which("bwrap"), "The ML suite requires bubblewrap")
    def test_ml_suite_runs_paired_problems_and_reports_a_regression(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            skill = root / "candidate"
            skill.mkdir()
            (skill / "SKILL.md").write_text("Candidate")
            report, attempts = self.run_comparison(root, skill, "skill", suite=True)
            self.assertEqual([(row["problem"], row["skill"]) for row in attempts], [
                ("serving_gate", False), ("serving_gate", True),
                ("feature_parity", True), ("feature_parity", False),
                ("monitoring_gate", False), ("monitoring_gate", True),
            ])
            self.assertIn("Keep the baseline. Correctness regressed on serving.", report)
            self.assertIn("| Task completion | 1/3 (33.3%) | 0/3 (0.0%) |", report)
            self.assertIn("| Existing behavior (P2P) | 13/13 (100.0%) | 13/13 (100.0%) |", report)
            self.assertEqual(report.count("\n| Local checks |"), 4)
            self.assertIn("| Local checks | 7/7 (100.0%) | 0/7 (0.0%) |", report)
            self.assertIn("| Median total tokens | 100 (n=3) | 90 (n=3) | -10.0% |", report)
            self.assertEqual(report.count("Pinned upstream problem"), 3)
            for name in ("serving", "feature-parity", "monitoring-regression"):
                self.assertIn(f"\n## {name}\n", report)

    @unittest.skipUnless(shutil.which("bwrap"), "Instruction replacement requires bubblewrap")
    def test_instruction_comparison_replaces_only_the_candidate_file_view(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            candidate = root / "candidate.md"
            candidate.write_text("Candidate instructions\n")
            report, attempts = self.run_comparison(root, candidate, "instructions")
            self.assertIn("    -Project instructions\n    +Candidate instructions", report)
            self.assertEqual([attempt["instructions"] for attempt in attempts],
                             ["Project instructions\n", "Candidate instructions\n",
                              "Candidate instructions\n", "Project instructions\n"])
            self.assertFalse(any(attempt["skill"] for attempt in attempts))
            self.assertEqual(report.count("Selected AGENTS.md** (trial-001, trial-002) — Full text observed"), 2)


if __name__ == "__main__":
    unittest.main()
