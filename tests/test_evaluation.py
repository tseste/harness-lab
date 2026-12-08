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
            settings.update(agent_binary_sha256="test", inference_identity={"endpoint": "mock"},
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

    def test_reuse_adds_to_the_selected_measured_setup_without_inference(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            task = task_source("serving")
            settings = {"harness": "codex", "model": "mock-only", "backend": "isolated-codex",
                        "reasoning_effort": "high", "timeout_seconds": 600, "agent_version": "test", "repeats": 1}
            settings.update(agent_binary_sha256="test", inference_identity={"endpoint": "mock"},
                            grader_identity={"pytest": "mock"}, execution_sha256="test")
            skills = []
            for name in ("accepted", "next"):
                path = root / name
                path.mkdir()
                (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\n{name}\n")
                skills.append(path)
            observed = []
            def execute(**kwargs):
                observed.append(sorted(p.parent.name for p in (kwargs["workspace"] / ".agents/skills").glob("*/SKILL.md")))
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
            row = {"status": "timeout", "tests": None, "trial_seconds": 10}
            meta = {"task": "serving", "task_inputs": {}, "settings": {"harness": "codex", "backend": "isolated-codex", "model": "test"}}
            render_report(root, root / "baseline", meta, [row], meta, [row])
            report = json.loads((root / "report.json").read_text())
            self.assertEqual(report["before"]["completion"], {"passed": 0, "total": 1})
            self.assertIsNone(report["before"]["cost_usd"]["median"])
            self.assertTrue(report["decision"].startswith("No decision"))


if __name__ == "__main__":
    unittest.main()
