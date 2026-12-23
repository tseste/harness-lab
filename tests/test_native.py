"""Exercise the native Codex command without an inference account."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from harness_lab.acquisition import cache_root


FIXTURE = r'''
import json
import os
from pathlib import Path
import sys

workspace = Path.cwd()
if sys.argv[1:2] == ["--version"]:
    print("codex-cli 0.172.0")
    sys.exit()
instructions = next((p / "AGENTS.md").read_text() for p in workspace.parents if (p / "AGENTS.md").exists())
profile = Path(os.environ["CODEX_HOME"])
assert (profile / "skills/ambient/SKILL.md").is_file()
candidate = workspace / ".agents/skills/candidate/SKILL.md"
if sys.argv[1:3] == ["debug", "prompt-input"]:
    texts = [f"# AGENTS.md instructions for {workspace}\n\n<INSTRUCTIONS>\n{instructions}</INSTRUCTIONS>",
             f"<skills_instructions>\n- `r1` = `{profile / 'skills'}`\n- `r2` = `{workspace / '.agents/skills'}`"
             "\n### Available skills\n- ambient: Ambient (file: r1/ambient/SKILL.md)"]
    if candidate.is_file() and DISCOVERY != "missing":
        texts[1] += "\n- candidate: Candidate (file: r2/candidate/SKILL.md)"
    print(json.dumps([{"content": [{"type": "input_text", "text": text}]} for text in texts]))
elif sys.argv[1:2] == ["app-server"]:
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        skills = [{"enabled": True, "name": "ambient", "scope": "user",
                   "path": str(profile / "skills/ambient/SKILL.md")}]
        if candidate.is_file() and DISCOVERY != "missing":
            skills.append({"enabled": True, "name": "candidate", "scope": "repo", "path": str(candidate)})
            if DISCOVERY == "duplicate":
                skills.append(dict(skills[-1], scope="user"))
        results = {"initialize": {}, "skills/list": {"data": [{"skills": skills}]},
                   "hooks/list": {"data": [{"hooks": []}]}, "plugin/list": {"marketplaces": []}}
        print(json.dumps({"id": message["id"], "result": results[message["method"]]}), flush=True)
elif sys.argv[1:2] == ["exec"]:
    if DISCOVERY == "failure":
        print("SECRET_TOKEN", file=sys.stderr)
        print(json.dumps({"type": "error", "message": "SECRET_TRACE"}))
        sys.exit(17)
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
    elif "Implement this specification" in prompt:
        modules = workspace / "mlops_bench_contracts"
        (module,) = modules.glob("[!_]*.py")
        problem = module.stem
        if problem == "serving_gate" and not candidate.is_file():
            module.write_text(module.read_text().replace("if 'baseline' == \"baseline\":", "if False:"))
    else:
        assert "data-quality-report.json" in prompt
    assert instructions.strip() in {"Project instructions", "Candidate instructions"}
    print(json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 88 if candidate.is_file() else 98, "output_tokens": 2}}))
'''


@unittest.skipIf(os.name == "nt", "The fixture uses an executable Python script")
class NativeCodexTests(unittest.TestCase):
    def test_private_diagnostics_refuse_redirected_state(self):
        from unittest.mock import patch
        from harness_lab.native_diagnostics import retain_evidence

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            redirect = root / "elsewhere"
            redirect.mkdir()
            (root / ".local").symlink_to(redirect)
            row = {"error": "private"}
            with patch.dict(os.environ, HOME=tmp):
                result = retain_evidence("run", [("attempt", row, root / "events", root / "grades")])
            self.assertEqual(result, (None, True))
            self.assertEqual(list(redirect.iterdir()), [])
            self.assertNotIn("evidence", row)

    def test_native_error_retains_private_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report, raw, stdout = self.run_evaluation(root, discovery="failure")
            self.assertNotIn("SECRET_", report + raw + stdout)
            self.assertIn("17", report)
            rows = json.loads(raw)["attempts"]
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertIn("17", row["failure_reason"])
                self.assertIn(row["failure_reason"], report)
                self.assertTrue(row["evidence"])
            self.assertNotEqual(rows[0]["evidence"], rows[1]["evidence"])
            logs = list(root.rglob("*.stderr"))
            self.assertEqual(len(logs), 2)
            for log in logs:
                self.assertIn("SECRET_TOKEN", log.read_text())
                self.assertFalse(log.parent.stat().st_mode & 0o077)
                self.assertFalse(log.stat().st_mode & 0o077)
                self.assertFalse(log.is_relative_to(root / "project"))
            self.assertTrue(any("SECRET_TRACE" in f.read_text() for f in root.rglob("*.jsonl")))

    def run_evaluation(self, root, source=None, change_type=None, *, suite=False, existing=False, discovery="normal", portable=False):
        project = root / "project"
        project.mkdir()
        (project / ".git").mkdir()
        (project / "AGENTS.md").write_text("Project instructions\n")
        (root / "home").mkdir()
        profile = root / "profile"
        ambient = profile / "skills/ambient/SKILL.md"
        ambient.parent.mkdir(parents=True)
        ambient.write_text("Ambient")
        cli = root / "codex"
        cli.write_text(f"#!/usr/bin/python3\nDISCOVERY={discovery!r}\n" + FIXTURE)
        cli.chmod(0o700)
        env = {**os.environ, "PATH": str(root) + os.pathsep + os.environ["PATH"], "CODEX_HOME": str(profile),
               "HOME": str(root / "home"), "HARNESS_LAB_CACHE": str(cache_root())}
        env.pop("HARNESS_LAB_INFERENCE_URL", None)
        if portable:
            env["PATH"] = str(root)
        task = ["--task", "release-verification", "--repeats", "2"]
        report_pattern = "harness-lab-report-*.md"
        previous = project / "baseline.md.attempts.json"
        if existing:
            report_pattern = "baseline.md"
            task += ["--output", report_pattern]
            previous.write_text("Earlier run")
        if suite:
            report_pattern = "suite-report.md"
            task = ["--task", "implement", "--perspective", "ml", "--repeats", "1", "--output", report_pattern]
        if suite == "mixed":
            task = ["--perspective", "ml", "--repeats", "1", "--output", report_pattern]
        result = subprocess.run(
            [sys.executable, "-I", "-m", "harness_lab", "eval", "--harness", "codex", *task,
             *(["--change", change_type, str(source)] if change_type else []), "--model", "fixture-model",
             "--agent-version", "0.172.0", "--reasoning-effort", "low", "--timeout-seconds", "20"],
            cwd=project, env=env, capture_output=True, text=True, timeout=60,
        )
        if discovery == "failure":
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            path, = project.glob(report_pattern)
            records, = project.glob("*.attempts.json")
            return path.read_text(), records.read_text(), result.stdout
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (report_path,) = project.glob(report_pattern)
        self.assertIn(str(report_path), result.stdout)
        records_path = Path(str(report_path) + ".attempts.json")
        expected = {".git", "AGENTS.md", report_path.name}
        if existing:
            self.assertEqual(previous.read_text(), "Earlier run")
            expected.add(previous.name)
            records_path, = set(project.glob("*.attempts.json")) - {previous}
        self.assertIn(str(records_path), result.stdout)
        self.assertIn(records_path.name, report_path.read_text())
        self.assertEqual({file.name for file in project.iterdir()},
                         expected | {records_path.name})
        records = json.loads(records_path.read_text())
        self.assertEqual(records["settings"]["model"], "fixture-model")
        self.assertNotIn("Candidate instructions", records_path.read_text())
        attempts = records["attempts"]
        self.assertIn("verified completions", report_path.read_text()[:450].lower())
        self.assertEqual(len({row["attempt_id"] for row in attempts}), len(attempts))
        self.assertEqual(len({row["run_id"] for row in attempts}), 1)
        for arm, summary in records["measurement"]["arms"].items():
            assigned = [a for a in attempts if a["arm"] == arm]
            self.assertEqual(summary["completion"]["total"], len(assigned))
            self.assertEqual(summary["tokens"]["total"], sum(a["tokens"] for a in assigned))
        self.assertEqual(set(records["measurement"]["tasks"]), {a["task"] for a in attempts})
        self.assertEqual(set(records["task_fingerprints"]), {row["task"] for row in attempts})
        count = 3 if suite else 2
        if suite == "mixed":
            plan = records["settings"]["selection"]
            count = len(plan["tasks"])
            self.assertEqual(plan["attempts"], len(attempts))
            self.assertEqual({row["id"] for row in plan["tasks"]}, {row["task"] for row in attempts})
            self.assertIn("serving", result.stdout)
        self.assertEqual(len(attempts), count * (2 if change_type else 1))
        arms = ["baseline", "candidate"] if change_type else ["baseline"]
        expected_order = [arm for i in range(count) for arm in (arms if i % 2 == 0 else arms[::-1])]
        self.assertEqual([row["arm"] for row in attempts], expected_order)
        self.assertEqual(len({(r["task"], r["arm"], r["trial"]) for r in attempts}), len(attempts))
        for row in attempts:
            self.assertIn("observed", row)
            self.assertEqual(row["execution_status"], "completed")
            if row["status"] == "passed":
                self.assertIsNone(row.get("evidence"))
            elif row["status"] == "failed" and sys.platform == "linux":
                private = root / "home/.local/state/harness-lab/evidence" / row["evidence"]
                self.assertTrue((private / "codex.jsonl").is_file())
                self.assertTrue(list(private.glob("*.log")))
                self.assertIn(row["failure_reason"], report_path.read_text())
            if not suite:
                self.assertEqual(row["task"], "release-verification")
                self.assertEqual(row["status"], "passed")
                self.assertEqual(row["tests"]["f2p"], {"passed": 2, "total": 2})
                self.assertEqual(row["tests"]["p2p"], {"passed": 3, "total": 3})
                has_skill = change_type == "skill" and row["arm"] == "candidate"
                self.assertEqual(row["tokens"], 90 if has_skill else 100)
                self.assertEqual(row["files_touched"], 1)
                self.assertEqual(row["lines_added"], 1)
                self.assertEqual(row["binary_files"], 0)
                self.assertEqual(row["failed_checks"], [])
                self.assertIsNone(row["agent_turns"])
                self.assertGreaterEqual(row["setup_seconds"], 0)
                self.assertGreater(row["grading_seconds"], 0)
                for key in ("run_id", "attempt_id", "setup_sha256", "coverage", "trace"):
                    self.assertIn(key, row)
        if change_type:
            self.assertEqual(records["change"]["type"], change_type)
            self.assertRegex(records["change"]["sha256"], r"^[0-9a-f]{64}$")
        else:
            self.assertNotIn("change", records)
            self.assertNotRegex(report_path.read_text().lower(),
                                r"candidate|comparison|declared change|differences|regressed|[+-]\d+\.\d+ pp")
            self.assertNotIn("candidate", records)
        self.assertEqual((project / "AGENTS.md").read_text(), "Project instructions\n")
        self.assertEqual(ambient.read_text(), "Ambient")
        self.assertEqual(records["settings"]["profile"], "everyday")
        for attempt in attempts:
            self.assertIn(attempt["isolation"], ("verified", "exploratory"))
            if change_type == "skill":
                exposure = attempt["skill_exposure"]
                expected_status = "available" if discovery == "normal" else discovery
                self.assertEqual(exposure["status"], expected_status if attempt["arm"] == "candidate" else "missing")
                self.assertEqual(exposure["invocation"], "unknown")
        return report_path.read_text(encoding="utf-8"), attempts

    @unittest.skipUnless(shutil.which("bwrap"), "Requires Linux bubblewrap")
    def test_mixed_perspective(self):
        for change in (None, "skill"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                skill = root / "candidate"
                skill.mkdir()
                (skill / "SKILL.md").write_text("Candidate")
                report, attempts = self.run_evaluation(root, skill, change, suite="mixed")
                self.assertIn("training-data-quality", {row["task"] for row in attempts})
                for term in ("mlops-bench", "harness-lab", "families", "subset", "completion"):
                    self.assertIn(term, report.lower())
                self.assertNotIn("pooled across all problems", report)
                for benchmark, total in (("harness-lab", 2), ("mlops-bench", 3)):
                    counts = "1/" + str(total)
                    if change:
                        counts += " | " + ("1/2" if total == 2 else "0/3")
                    self.assertIn(f"| `{benchmark}` | {counts} |", report)
                self.assertNotIn("| Task completion | 2/5", report)

    def test_unverified_skill_does_not_earn_a_comparison(self):
        for state in ("missing", "duplicate"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                skill = root / "candidate"
                skill.mkdir()
                (skill / "SKILL.md").write_text("Candidate")
                report, attempts = self.run_evaluation(root, skill, "skill", discovery=state)
                self.assertIn("exploratory", report.lower())
                self.assertIn(state, report.lower())
                self.assertNotIn("-10.0%", report)
                self.assertEqual([row["status"] for row in attempts], ["passed"] * 4)

    def test_native_repeated_output_preserves_previous_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.run_evaluation(Path(temporary).resolve(), existing=True)

    def test_unavailable_isolation_is_exploratory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            skill = root / "candidate"
            skill.mkdir()
            (skill / "SKILL.md").write_text("Candidate")
            report, attempts = self.run_evaluation(root, skill, "skill", portable=True)
            self.assertIn("exploratory", report.lower())
            self.assertNotIn("-10.0%", report)
            self.assertEqual({row["isolation"] for row in attempts}, {"exploratory"})

    def test_native_baseline_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            report, attempts = self.run_evaluation(Path(temporary).resolve())
            self.assertEqual(["candidate" in attempt["observed"]["Prompt skills"] for attempt in attempts], [False, False])
            for text in ("release-verification", "2/2", "4/4", "6/6", "trial-001", "trial-002", "ambient"):
                self.assertIn(text, report)

    @unittest.skipUnless(shutil.which("bwrap"), "The ML suite requires bubblewrap")
    def test_native_suite_baseline_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            report, attempts = self.run_evaluation(Path(temporary).resolve(), suite=True)
            self.assertEqual(len(attempts), 3)
            self.assertIn("1/3", report)
            self.assertIn("Local checks", report)
            for name in ("serving", "feature-parity", "monitoring-regression"):
                self.assertIn(name, report)

    def test_native_comparison_reports_observed_configuration_and_results(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            skill = root / "candidate"
            skill.mkdir()
            (skill / "SKILL.md").write_text("Candidate")
            report, attempts = self.run_evaluation(root, skill, "skill")
            self.assertIn("| Task completion | 2/2 (100.0%) | 2/2 (100.0%) |", report)
            self.assertIn("| Existing behavior (P2P) | 6/6 (100.0%) | 6/6 (100.0%) |", report)
            if shutil.which("bwrap"):
                self.assertIn("| Median total tokens | 100 (n=2) | 90 (n=2) | -10.0% |", report)
            else:
                self.assertIn("exploratory", report.lower())
            self.assertIn("Project instructions** (trial-001, trial-002) — AGENTS.md context", report)
            self.assertIn("Prompt skills** (trial-001, trial-002) — ambient, candidate", report)
            self.assertIn("trial-001 · Prompt skills — + candidate", report)
            self.assertEqual(["candidate" in attempt["observed"]["Prompt skills"] for attempt in attempts], [False, True, True, False])
            self.assertEqual(len({tuple(row["observed"]["Project instructions"]) for row in attempts}), 1)

    @unittest.skipUnless(shutil.which("bwrap"), "The ML suite requires bubblewrap")
    def test_ml_suite_runs_paired_problems_and_reports_a_regression(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            skill = root / "candidate"
            skill.mkdir()
            (skill / "SKILL.md").write_text("Candidate")
            report, attempts = self.run_evaluation(root, skill, "skill", suite=True)
            self.assertEqual([(row["task"], "candidate" in row["observed"]["Prompt skills"]) for row in attempts], [
                ("serving", False), ("serving", True),
                ("feature-parity", True), ("feature-parity", False),
                ("monitoring-regression", False), ("monitoring-regression", True),
            ])
            self.assertIn("regressed on serving", report)
            self.assertIn("inconclusive", report.lower())
            self.assertIn("| Task completion | 1/3 (33.3%) | 0/3 (0.0%) |", report)
            self.assertIn("| Existing behavior (P2P) | 13/13 (100.0%) | 13/13 (100.0%) |", report)
            self.assertEqual(report.count("\n| Local checks |"), 4)
            self.assertIn("| Local checks | 7/7 (100.0%) | 0/7 (0.0%) |", report)
            self.assertIn("| Median total tokens | 100 (n=3) | 90 (n=3) | -10.0% |", report)
            self.assertEqual(report.count("Pinned upstream problem"), 3)
            for name in ("serving", "feature-parity", "monitoring-regression"):
                self.assertIn(f"\n## {name}\n", report)

    @unittest.skipUnless(shutil.which("bwrap"), "Instruction replacement requires bubblewrap")
    def test_identical_instructions_do_not_earn_a_comparison(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            candidate = root / "candidate.md"
            candidate.write_text("Project instructions\n")
            report, _ = self.run_evaluation(root, candidate, "instructions")
            self.assertIn("exploratory", report.lower())
            self.assertNotIn("Both setups achieved", report)
            self.assertNotIn("+0.0 pp", report)

    @unittest.skipUnless(shutil.which("bwrap"), "Instruction replacement requires bubblewrap")
    def test_instruction_comparison_replaces_only_the_candidate_file_view(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            candidate = root / "candidate.md"
            candidate.write_text("Candidate instructions\n")
            report, attempts = self.run_evaluation(root, candidate, "instructions")
            self.assertIn("    -Project instructions\n    +Candidate instructions", report)
            for row in attempts:
                expected_text = "Project instructions" if row["arm"] == "baseline" else "Candidate instructions"
                digest = hashlib.sha256((expected_text + "\n").encode()).hexdigest()
                self.assertIn(digest, row["observed"]["Selected AGENTS.md"][0])
            self.assertFalse(any("candidate" in attempt["observed"]["Prompt skills"] for attempt in attempts))
            self.assertEqual(report.count("Selected AGENTS.md** (trial-001, trial-002) — Full text observed"), 2)


if __name__ == "__main__":
    unittest.main()
