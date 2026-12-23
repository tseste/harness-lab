"""Regressions for declared inputs and honest saved-run comparisons."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness_lab.evaluation import (copy_input, execute_arm, fingerprint, inventory, load_baseline,
                                    materialize_trial, render_report, task_source, write_json)
from harness_lab.execution import sandbox_command
from harness_lab.setup import apply_setup


class EvaluationTests(unittest.TestCase):
    def test_trial_uses_exact_published_setup_and_only_declared_skill(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "random-user-home"
            sentinel = home / ".agents/skills/random/SKILL.md"
            sentinel.parent.mkdir(parents=True)
            sentinel.write_text("Never leak this unrelated random user skill.")
            candidate = root / "candidate"
            candidate.mkdir()
            (candidate / "SKILL.md").write_text("---\nname: candidate\ndescription: test\n---\nDeclared skill.\n")
            task = task_source("serving")
            with patch.dict(os.environ, {"HOME": str(home), "CODEX_HOME": str(home / ".codex")}):
                baseline, profile, setup = materialize_trial(root / "baseline", task, "codex", None)
                variant, variant_profile, variant_setup = materialize_trial(root / "variant", task, "codex", candidate)
            expected = root / "setup-command"
            copy_input(task["workspace"], expected)
            expected_setup = apply_setup(expected, "codex")
            self.assertEqual(inventory(expected), inventory(baseline))
            self.assertEqual(setup, expected_setup)
            self.assertEqual(setup, variant_setup)
            self.assertEqual(inventory(profile), [])
            self.assertEqual(inventory(variant_profile), [])
            added = [entry for entry in inventory(variant) if entry not in inventory(baseline)]
            self.assertEqual([entry["path"] for entry in added], [".agents/skills/candidate/SKILL.md"])
            if shutil.which("bwrap"):
                check = ("from pathlib import Path; "
                         f"assert not Path({str(sentinel)!r}).exists(); "
                         "assert not Path('/home/agent/.agents/skills/random/SKILL.md').exists(); "
                         "assert not Path('/home/agent/.codex/skills/random/SKILL.md').exists(); "
                         "assert Path('/workspace/.agents/skills/candidate/SKILL.md').is_file()")
                subprocess.run([*sandbox_command(workspace=variant, profile=variant_profile),
                                "/usr/bin/python3", "-c", check], check=True,
                               env={**os.environ, "HOME": str(home)})

    def test_saved_candidate_is_a_valid_baseline_and_inputs_must_match(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            candidate = root / "candidate"
            candidate.mkdir()
            task = task_source("serving")
            settings = {"harness": "codex", "model": "pinned-model", "backend": "isolated-codex",
                        "reasoning_effort": "high", "timeout_seconds": 600, "agent_version": "test", "repeats": 1}
            settings.update(profile="clean", agent_binary_sha256="test", inference_identity={"endpoint": "mock"},
                            grader_identity={"pytest": "mock"}, execution_sha256="test")
            meta = {"schema": 1, "settings": settings, "task_inputs": task["inputs"], "candidate": {"name": "accepted"}}
            overlay = candidate / "setup"
            overlay.mkdir()
            (overlay / "AGENTS.md").write_text("Saved baseline guidance")
            entries = inventory(overlay)
            meta["setup"] = {"files": entries, "sha256": fingerprint(entries)}
            write_json(candidate / "run.json", meta)
            write_json(candidate / "results.json", [{"status": "passed"}])
            path, loaded, rows = load_baseline(root, task, settings)
            self.assertEqual(path, candidate)
            self.assertEqual(loaded["candidate"]["name"], "accepted")
            self.assertEqual(len(rows), 1)
            with self.assertRaisesRegex(ValueError, "model"):
                load_baseline(root, task, {**settings, "model": "different"})
            for key, value in (("profile", "everyday"), ("repeats", 2)):
                with self.assertRaisesRegex(ValueError, key):
                    load_baseline(root, task, {**settings, key: value})
            changed = {**task["inputs"], "local_checks_sha256": "0" * 64}
            with self.assertRaisesRegex(ValueError, "inputs"):
                load_baseline(root, {**task, "inputs": changed}, settings)

    def test_reuse_adds_to_the_selected_measured_setup_without_inference(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            task = task_source("serving")
            settings = {"harness": "codex", "model": "mock-only", "backend": "isolated-codex",
                        "reasoning_effort": "high", "timeout_seconds": 600, "agent_version": "test", "repeats": 1}
            settings.update(profile="clean", agent_binary_sha256="test", inference_identity={"endpoint": "mock"},
                            grader_identity={"pytest": "mock"}, execution_sha256="test")
            skills = []
            for name in ("accepted", "next"):
                path = root / name
                path.mkdir()
                (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\n{name}\n")
                skills.append(path)
            observed = []
            guidance = []

            def execute(**kwargs):
                observed.append(sorted(p.parent.name for p in (kwargs["workspace"] / ".agents/skills").glob("*/SKILL.md")))
                guidance.append(kwargs.get("developer_instructions"))
                kwargs["output"].mkdir()
                (kwargs["output"] / "events.jsonl").write_text('{"fixture":true}\n')
                return {"status": "completed", "input_tokens": 5, "output_tokens": 2,
                        "agent_seconds": 1, "provenance": {"backend": "mock, no inference"}}
            scores = {"f2p": {"passed": 3, "total": 3}, "p2p": {"passed": 4, "total": 4}}
            with patch("harness_lab.execution.execute_trial", side_effect=execute), \
                    patch("harness_lab.evaluation.grade", return_value=scores):
                first = root / "first-arm"
                meta, rows = execute_arm(first, task, settings, skills[0], Path("unused"), {})
                path, loaded, saved_rows = load_baseline(first, task, settings)
                self.assertEqual(rows, saved_rows)
                second_meta, _ = execute_arm(root / "second-arm", task, settings, skills[1], Path("unused"), {},
                                             inherited_setup=path / "setup", published_setup=loaded["published_setup"])
            self.assertEqual(observed, [["accepted"], ["accepted", "next"]])
            self.assertEqual(guidance[0], guidance[1])
            self.assertIn(".codex/harness-lab/JUDGMENT.md", guidance[0] or "")
            first_files = {entry["path"]: entry for entry in meta["setup"]["files"]}
            second_files = {entry["path"]: entry for entry in second_meta["setup"]["files"]}
            self.assertTrue(all(second_files[path] == entry for path, entry in first_files.items()))
            self.assertEqual(second_meta["published_setup"], meta["published_setup"])
            (first / "setup/.agents/skills/accepted/SKILL.md").write_text("tampered")
            with self.assertRaisesRegex(ValueError, "hashes"):
                load_baseline(first, task, settings)

    def test_report_does_not_invent_usage_or_claim_timeout_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            row = {"status": "timeout", "task": "serving", "trial": "trial-001", "tests": None, "trial_seconds": 10}
            meta = {"task": "serving", "task_inputs": {}, "settings": {"harness": "codex", "backend": "isolated-codex", "model": "test"}}
            render_report(root, root / "baseline", meta, [row], meta, [row])
            report = json.loads((root / "report.json").read_text())
            self.assertEqual(report["before"]["completion"], {"passed": 0, "total": 1})
            self.assertIsNone(report["before"]["cost_usd"]["median"])
            self.assertTrue(report["decision"].startswith("No decision"))


class ReportDecisionTests(unittest.TestCase):
    @staticmethod
    def row(f2p, status="failed", p2p=3, **metrics):
        return {"status": status, "tests": {"f2p": {"passed": f2p, "total": 3},
                                            "p2p": {"passed": p2p, "total": 3}},
                "trial_seconds": 10, **metrics}

    def report(self, before, after):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            meta = {"task": "serving", "task_inputs": {}, "settings": {
                "harness": "codex", "backend": "isolated-codex", "model": "test"}}
            def identified(rows):
                return [{"task": "serving", "trial": f"trial-{i:03d}", **row} for i, row in enumerate(rows, 1)]

            render_report(root, root / "baseline", meta, identified(before), meta, identified(after))
            return json.loads((root / "report.json").read_text()), (root / "report.md").read_text()

    def test_missing_repeat_ids_cannot_be_paired_by_position(self):
        from harness_lab.evaluation import compare_results

        row = self.row(1, tokens=10)
        self.assertFalse(compare_results([row], [row])[2])

    def test_equal_counts_with_different_trial_ids_suppress_deltas(self):
        report, markdown = self.report([self.row(1, trial="trial-001", tokens=10)],
                                       [self.row(2, trial="trial-002", tokens=5)])
        self.assertFalse(report["matched_coverage"])
        self.assertIsNone(report["relative_changes"]["tokens"])
        self.assertNotIn("-50.0%", markdown)

    def test_unmatched_trials_show_arm_counts_without_a_comparative_decision(self):
        before = [self.row(0, tokens=10), self.row(3, status="passed", tokens=30)]
        after = [self.row(3, status="passed", tokens=5)]
        report, markdown = self.report(before, after)
        self.assertTrue(report["decision"].startswith("No comparative decision"))
        self.assertIn("matching trial coverage", report["decision"])
        self.assertFalse(report["matched_coverage"])
        self.assertEqual(report["before"]["infrastructure_failures"], 0)
        self.assertEqual(report["after"]["infrastructure_failures"], 0)
        self.assertIn("Coverage: 2 baseline and 1 candidate trials.", markdown)
        self.assertIn("| Task completion | 1/2 (50.0%) | 1/1 (100.0%) | N/A |", markdown)
        self.assertIn("| New behavior (F2P) | 3/6 (50.0%) | 3/3 (100.0%) | N/A |", markdown)
        self.assertIn("| Median total tokens | 20 (n=2) | 5 (n=1) | N/A |", markdown)
        self.assertTrue(all(change is None for change in report["relative_changes"].values()))

    def test_one_extra_completion_is_inconclusive_in_either_direction(self):
        from harness_lab.native import suite_decision
        from harness_lab.evaluation import compare_results

        zero = [dict(self.row(1), task="a", trial=str(i)) for i in range(3)]
        one = [dict(self.row(3, status="passed"), task="a", trial="0"), *zero[1:]]
        for before, after in ((zero, one), (one, zero)):
            result = compare_results(before, after)
            self.assertTrue(result[2])
            for decision in (result[3], suite_decision([("a", result)])):
                self.assertIn("inconclusive", decision.lower())
                self.assertNotRegex(decision.lower(), "keep the baseline|candidate improved|adopt")

    def test_equal_incomplete_completion_does_not_hide_f2p_regression(self):
        report, markdown = self.report([self.row(1), self.row(2)], [self.row(0), self.row(0)])
        self.assertEqual(report["before"]["completion"], {"passed": 0, "total": 2})
        self.assertEqual(report["after"]["completion"], {"passed": 0, "total": 2})
        self.assertIn("new behavior (F2P)", report["decision"])
        self.assertIn("inconclusive", report["decision"].lower())
        self.assertIn("| New behavior (F2P) | 3/6 (50.0%) | 0/6 (0.0%) | -50.0 pp |", markdown)

    def test_partial_f2p_gain_does_not_claim_a_reliable_task_solution(self):
        report, _ = self.report([self.row(0), self.row(0)], [self.row(1), self.row(2)])
        self.assertIn("new behavior (F2P)", report["decision"])
        self.assertIn("task completion tied below full", report["decision"])
        self.assertIn("inconclusive", report["decision"].lower())

    def test_competing_correctness_changes_name_both_directions(self):
        partial = [self.row(2), self.row(2)]
        one_complete = [self.row(3, status="passed"), self.row(0)]
        cases = ((partial, one_complete, "new behavior (F2P)", "task completion"),
                 (one_complete, partial, "task completion", "new behavior (F2P)"),
                 ([self.row(1), self.row(1)],
                  [self.row(3, status="passed"), self.row(2, p2p=2)],
                  "existing behavior (P2P)", "task completion, new behavior (F2P)"))
        for before, after, regressed, improved in cases:
            with self.subTest(regressed=regressed):
                report, _ = self.report(before, after)
                self.assertIn("regress", report["decision"].lower())
                self.assertIn(regressed, report["decision"])
                self.assertIn(improved, report["decision"])
                self.assertIn("inconclusive", report["decision"].lower())

    def test_full_correctness_and_completion_improvement_retain_pilot_limits(self):
        passed = [self.row(3, status="passed")]
        for before, expected in (([self.row(2)], "Inconclusive"),
                                 (passed, "Both setups achieved full correctness")):
            with self.subTest(expected=expected):
                report, _ = self.report(before, passed)
                self.assertTrue(report["decision"].startswith(expected))

    def test_graded_timeout_is_incomplete_and_partial_usage_has_no_delta(self):
        before = [self.row(3, status="timeout", tokens=100), self.row(3, status="timeout", tokens=100)]
        after = [self.row(3, status="timeout", tokens=50), self.row(3, status="timeout")]
        report, markdown = self.report(before, after)
        self.assertEqual(report["after"]["completion"], {"passed": 0, "total": 2})
        self.assertIn("Correctness tied below full completion", report["decision"])
        self.assertEqual(report["after"]["tokens"]["median"], 50)
        self.assertEqual(report["after"]["tokens"]["n"], 1)
        self.assertIsNone(report["relative_changes"]["tokens"])
        self.assertIsNone(report["after"]["cost_usd"]["median"])
        self.assertIn("| Median total tokens | 100 (n=2) | 50 (n=1) | N/A |", markdown)


if __name__ == "__main__":
    unittest.main()
