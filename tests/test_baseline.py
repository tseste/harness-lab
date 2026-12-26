"""Run the endpoint CLI against a deterministic solver and the real data grader."""
from contextlib import redirect_stderr
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from harness_lab import evaluation


class BaselineTests(unittest.TestCase):
    def test_baseline_metrics_keep_failures_and_unknown_usage_visible(self):
        rows = [{"status": "timeout", "tests": {
            "f2p": {"passed": 1, "total": 2}, "p2p": {"passed": 3, "total": 3},
            "local": {"passed": 4, "total": 7}}},
            {"status": "error", "tests": None}]
        table = "\n".join(evaluation.baseline_table(evaluation.summarize(rows)))
        for text in ("0/2", "1/2", "3/3", "4/7", "Infrastructure failures", "N/A"):
            self.assertIn(text, table)
        self.assertNotRegex(table.lower(), "candidate|change|delta|comparison")

    def test_endpoint_never_silently_substitutes_an_everyday_profile(self):
        stderr = io.StringIO()
        with patch.dict(os.environ, HARNESS_LAB_INFERENCE_URL="http://localhost:9000"), \
                redirect_stderr(stderr), self.assertRaises(SystemExit) as error:
            evaluation.main(["--harness", "codex", "--model", "fixture", "--profile", "everyday"])
        self.assertEqual(error.exception.code, 2)
        self.assertIn("clean", stderr.getvalue())

    def test_saved_baseline_requires_a_change(self):
        stderr = io.StringIO()
        with patch.dict(os.environ, HARNESS_LAB_INFERENCE_URL="http://localhost:9000"), \
                redirect_stderr(stderr), self.assertRaises(SystemExit) as error:
            evaluation.main(["--harness", "codex", "--model", "fixture", "--baseline", "old"])
        self.assertEqual(error.exception.code, 2)
        self.assertIn("--baseline", stderr.getvalue().splitlines()[-1])
        self.assertIn("--change", stderr.getvalue().splitlines()[-1])


@unittest.skipUnless(shutil.which("bwrap"), "Isolated grading requires bubblewrap")
class EndpointTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.skill = self.root / "example"
        self.skill.mkdir()
        (self.skill / "SKILL.md").write_text("---\nname: example\ndescription: test\n---\nExample.")
        self.observed = []

    def solve(self, **kwargs):
        workspace = kwargs["workspace"]
        self.observed.append((workspace / ".agents/skills/example/SKILL.md").exists())
        kwargs["output"].mkdir()
        (workspace / "verdict.json").write_text(json.dumps({
            "decision": "hold", "mismatched_ids": ["risk-model"]}))
        return {"status": "completed", "agent_seconds": 1, "input_tokens": 7, "output_tokens": 3}

    def evaluate(self, name, *args, exit_code=0):
        work = self.root / name
        output = work / "custom.md"
        which = shutil.which

        def locate(name):
            return "/usr/bin/true" if name == "codex" else which(name)

        with patch.dict(os.environ, HARNESS_LAB_INFERENCE_URL="http://localhost:9000"), \
                patch("harness_lab.execution.execute_trial", side_effect=self.solve), \
                patch("harness_lab.evaluation.shutil.which", side_effect=locate):
            code = evaluation.main(["--harness", "codex", "--model", "fixture",
                                    "--task", "release-verification", "--repeats", "1",
                                    "--work", str(work), "--output", str(output), *args])
        self.assertEqual(code, exit_code)
        run, = (work / "runs").iterdir()
        self.assertEqual(output.read_bytes(), (run / "report.md").read_bytes())
        return run

    def test_release_baseline_then_skill(self):
        run = self.evaluate("single")
        self.assertEqual(self.observed, [False])
        self.assertEqual(list((run / "baseline/setup").iterdir()), [])
        self.assertNotIn("Published setup", (run / "report.md").read_text())
        self.assertIsNone(json.loads((run / "report.json").read_text()).get("published_setup"))
        self.assertFalse((run / "candidate").exists())
        self.assertFalse((run / "inputs/skill").exists())
        report = json.loads((run / "report.json").read_text())
        self.assertEqual(report["baseline"]["completion"], {"passed": 1, "total": 1})
        self.assertEqual(report["measurement"]["arms"]["baseline"]["files_touched"]["total"], 1)
        self.assertIn("verified completions", (run / "report.md").read_text()[:450].lower())
        self.assertEqual(report["attempts"][0]["files_touched"], 1)
        attempt, = report["attempts"]
        for path in attempt["evidence"].values():
            self.assertTrue((run / path).exists(), path)
        self.assertEqual((run / report["results"]), run / "baseline/results.json")
        for key in ("after", "candidate", "relative_changes", "decision", "matched_coverage"):
            self.assertNotIn(key, report)
        markdown = (run / "report.md").read_text()
        self.assertNotRegex(markdown.lower(), "candidate|comparison|regress|delta")
        self.assertIn("subset", markdown.lower())
        self.assertEqual(report["task_index"]["benchmark"], "harness-lab")
        self.assertTrue(report["settings"]["selection"]["subset"])
        for text in ("release-verification", "1/1", "2/2", "3/3", "fixture"):
            self.assertIn(text, markdown)
        paired = self.evaluate("pair", "--skill", str(self.skill))
        self.assertEqual(self.observed, [False, False, True])
        comparison = json.loads((paired / "report.json").read_text())
        self.assertEqual(comparison["before"]["completion"], comparison["after"]["completion"])
        self.assertEqual(len(comparison["attempts"]), 2)
        self.assertIn("verified completions", (paired / "report.md").read_text()[:450].lower())
        self.assertIsNone(comparison["measurement"]["paired"])
        for arm in (run / "baseline", paired / "baseline", paired / "candidate"):
            row, = json.loads((arm / "results.json").read_text())
            self.assertEqual(row, json.loads((arm / "trial-001/result.json").read_text()))
            self.assertEqual(row["task"], "release-verification")
            self.assertEqual(row["status"], "passed")
            self.assertEqual(row["tokens"], 10)
        reused = self.evaluate("reuse", "--baseline", str(run / "baseline"), "--change", "skill", str(self.skill))
        self.assertEqual(self.observed, [False, False, True, True])

        # A copied public report is sufficient, including when a baseline was reused.
        for source in (run, paired, reused):
            with tempfile.TemporaryDirectory() as offline:
                shutil.copyfile(source / "report.json", Path(offline) / "report.json")
                result = subprocess.run([sys.executable, "-IB", "-m", "harness_lab", "analyze", "report.json"],
                                        cwd=offline, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("release-verification", result.stdout)
                self.assertIn("1/1", result.stdout)
                self.assertEqual("candidate" in result.stdout.lower(), source != run)

    def test_paired_order_and_unverified_exposure(self):
        run = self.evaluate("alternating", "--repeats", "3", "--skill", str(self.skill))
        self.assertEqual(self.observed, [False, True, True, False, False, True])
        for arm in ("baseline", "candidate"):
            meta = json.loads((run / arm / "run.json").read_text())
            self.assertEqual(meta["settings"]["profile"], "clean")
            rows = json.loads((run / arm / "results.json").read_text())
            self.assertEqual([r["trial"] for r in rows], ["trial-001", "trial-002", "trial-003"])
            for row in rows:
                self.assertEqual(row["skill_exposure"]["status"], "unknown")
                self.assertEqual(row["skill_exposure"]["invocation"], "unknown")
        report = json.loads((run / "report.json").read_text())
        self.assertIn("exploratory", report["decision"].lower())
        self.assertFalse(any(value is not None for value in report["relative_changes"].values()))

    def test_verified_addition_uses_discovery_and_frozen_bytes(self):
        solve = self.solve
        digest = hashlib.sha256((self.skill / "SKILL.md").read_bytes()).hexdigest()

        def observed(**kwargs):
            result = solve(**kwargs)
            installed = kwargs["workspace"] / ".agents/skills/example/SKILL.md"
            if installed.exists():
                self.assertEqual(hashlib.sha256(installed.read_bytes()).hexdigest(), digest)
                skills = [{"name": "example", "path": "/workspace/.agents/skills/example/SKILL.md"}]
            else:
                (self.skill / "SKILL.md").write_text("changed after baseline")
                skills = []
            return {**result, "prompt_skills": skills, "isolation": "verified", "profile": "clean"}

        self.solve = observed
        run = self.evaluate("observed", "--skill", str(self.skill))
        row, = json.loads((run / "candidate/results.json").read_text())
        self.assertEqual(row["skill_exposure"]["status"], "available")
        self.assertEqual(row["skill_exposure"]["matches"][0]["sha256"], digest)
        report = json.loads((run / "report.json").read_text())
        self.assertNotIn("exploratory", report["decision"].lower())
        self.assertTrue(report["measurement"]["paired"]["matched"])
        self.assertEqual(report["measurement"]["paired"]["files_touched"]["median"], 0)
        self.assertNotEqual(*[row["setup_sha256"] for row in report["attempts"]])

    def test_prepared_diff_and_failed_check_evidence(self):
        def incomplete(**kwargs):
            kwargs["output"].mkdir()
            (kwargs["workspace"] / "notes.txt").write_text("private answer")
            return {"status": "completed", "agent_seconds": 1.5, "input_tokens": 25,
                    "cached_input_tokens": 10, "output_tokens": 3, "tool_calls": 3, "agent_turns": 2}

        self.solve = incomplete
        run = self.evaluate("incomplete", "--skill", str(self.skill))
        for arm in ("baseline", "candidate"):
            row, = json.loads((run / arm / "results.json").read_text())
            self.assertEqual(row["files_touched"], 1)
            self.assertEqual(row["lines_added"], 1)
            self.assertEqual(row["lines_deleted"], 0)
            self.assertEqual(row["tokens"], 28)
            self.assertTrue(row["failed_checks"])
            self.assertNotIn("private answer", json.dumps(row["failed_checks"]))
            self.assertGreaterEqual(row["setup_seconds"], 0)
            self.assertGreater(row["grading_seconds"], 0)
            for key in ("run_id", "attempt_id", "setup_sha256", "coverage", "trace"):
                self.assertIn(key, row)

    def test_setup_failure_preserves_assignments(self):
        with patch("harness_lab.evaluation.materialize_trial", side_effect=OSError("private detail")):
            run = self.evaluate("setup-error", "--repeats", "2", exit_code=2)
        report = json.loads((run / "report.json").read_text())
        self.assertEqual(len(report["attempts"]), 2)
        self.assertEqual(report["baseline"]["completion"], {"passed": 0, "total": 2})
        self.assertEqual(report["baseline"]["infrastructure_failures"], 2)
        self.assertNotIn("private detail", json.dumps(report))
        for row in report["attempts"]:
            self.assertIsNone(row["agent_seconds"])
            self.assertIsNone(row["files_touched"])
            for path in row["evidence"].values():
                self.assertTrue((run / path).exists())

    def test_infrastructure_error_still_writes_a_baseline(self):
        self.solve = lambda **kwargs: {"status": "error", "error": "fixture unavailable"}
        run = self.evaluate("error", exit_code=2)
        report = json.loads((run / "report.json").read_text())
        self.assertEqual(report["baseline"]["infrastructure_failures"], 1)
        self.assertNotIn("fixture unavailable", json.dumps(report))
        self.assertEqual(report["measurement"]["arms"]["baseline"]["infrastructure_failures"], 1)
        self.assertEqual(report["baseline"]["completion"]["total"], 1)

    def test_timeout_remains_incomplete_even_with_passing_checks(self):
        solve = self.solve
        self.solve = lambda **kwargs: {**solve(**kwargs), "status": "timeout"}
        run = self.evaluate("timeout")
        report = json.loads((run / "report.json").read_text())
        self.assertEqual(report["baseline"]["completion"], {"passed": 0, "total": 1})
        self.assertEqual(report["baseline"]["f2p"]["passed"], 2)
        self.assertIn("timeout", (run / "report.md").read_text().lower())
