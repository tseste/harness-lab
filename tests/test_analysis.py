"""Offline findings must stand on the saved public records alone."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from harness_lab.reporting import build_report


def attempt(n, status="failed", *, arm="baseline", task="catalog"):
    run = "a" * 32
    trial = f"trial-{n:03d}"
    key = f"{run}/problem-0-{arm}-{trial}"
    row = dict(run_id=run, attempt_id=key, arm=arm, trial=trial, task=task, status=status,
               isolation="verified", profile="clean", setup_sha256="b" * 64,
               failed_checks=None, tests=None, trace=None, coverage={"trace": "unknown"})
    if status in ("passed", "failed"):
        row.update(tests={"f2p": {"passed": int(status == "passed"), "total": 1}},
                   failed_checks=[] if status == "passed" else ["f2p:test_cursor"])
    return row


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "moved report.attempts.json"

    def analyze(self, rows, *, comparable=False, invalid=False):
        data = {"schema": 1, "attempts": rows, "measurement": build_report(rows, comparable=comparable)}
        self.path.write_text(json.dumps(data))
        return self.invoke(invalid)

    def invoke(self, invalid=False):
        before = self.path.read_bytes()
        result = subprocess.run([sys.executable, "-IB", "-m", "harness_lab", "analyze", self.path.name],
                                cwd=self.root, text=True, capture_output=True, timeout=10,
                                env=dict(os.environ, HOME=str(self.root), PATH="", HARNESS_LAB_OFFLINE="1"))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertNotIn("Traceback", result.stderr)
        if invalid:
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)
            self.assertTrue(result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_recurring_check_uses_assigned_denominator_and_portable_evidence(self):
        rows = [attempt(1), attempt(2), attempt(3, "passed"), attempt(4, "timeout")]
        rows[0].update(trace={"reference": rows[0]["attempt_id"] + "#trace",
                              "opencode_jsonl": {"events": {"step_finish": 1}}},
                       coverage={"trace": "measured"})
        rows[1]["evidence"] = {"agent": "../../PRIVATE_PATH"}
        report = self.analyze(rows)
        self.assertEqual(report, self.invoke())
        self.assertIn("2/4", report)
        self.assertIn("1/4", report)
        self.assertIn("f2p:test_cursor", report)
        self.assertIn("catalog", report)
        self.assertIn("timeout", report.lower())
        for row in (rows[0], rows[1], rows[3]):
            self.assertIn(row["attempt_id"], report)
        self.assertIn("/attempts/0", report)
        self.assertIn("/attempts/1", report)
        self.assertIn("trace", report.lower())
        self.assertRegex(report.lower(), "possible|plausible|may|could")
        self.assertRegex(report.lower(), "limit|cannot|unknown")
        self.assertNotIn("PRIVATE_PATH", report)
        self.assertNotIn("candidate", report.lower())

    def test_comparison_respects_qualification(self):
        rows = [attempt(1, "passed"), attempt(1, arm="candidate")]
        report = self.analyze(rows, comparable=True)
        self.assertIn("regress", report.lower())
        self.assertIn("candidate", report.lower())
        self.assertIn(rows[0]["attempt_id"], report)
        self.assertIn(rows[1]["attempt_id"], report)
        exploratory = self.analyze(rows)
        self.assertIn("exploratory", exploratory.lower())
        self.assertNotIn("regressed", exploratory.lower())

    def test_rejects_ambiguous_or_invalid_records(self):
        for rows in ([], [attempt(1), attempt(1)]):
            with self.subTest(rows=rows):
                self.analyze(rows, invalid=True)
        for data in ("{", "null", '{"schema":2,"attempts":[{}]}', '{"schema":1,"attempts":[{}]}'):
            self.path.write_text(data)
            self.invoke(invalid=True)

    def test_runs_without_setup_execution_network_or_writes(self):
        rows = [attempt(1, "grader_error")]
        rows[0]["evidence"] = {"result": "../private/result.json"}
        expected = self.analyze(rows)
        script = """
import os, runpy, sys
for module in ("setup", "clean_apply", "execution", "evaluation", "native", "acquisition", "grading"):
    sys.modules["harness_lab." + module] = None

def protect(event, args):
    if event == "open":
        name, _, flags = args
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC) or "private" in str(name):
            raise AssertionError(event)
    if event.startswith(("socket.", "subprocess.")) or event in ("os.remove", "os.rename", "os.mkdir"):
        raise AssertionError(event)

sys.addaudithook(protect)
runpy.run_module("harness_lab", run_name="__main__")
"""
        result = subprocess.run([sys.executable, "-IB", "-c", script, "analyze", self.path.name],
                                cwd=self.root, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, expected)
        self.assertIn(rows[0]["attempt_id"], expected)
        self.assertIn("grader", expected.lower())

    def test_distinct_tasks_and_missing_check_ids(self):
        rows = [attempt(1), attempt(2), attempt(3, task="inventory")]
        rows[1]["failed_checks"] = None
        report = self.analyze(rows)
        self.assertIn("1/2", report)
        self.assertIn("1/1", report)
        self.assertIn("inventory", report)
        self.assertIn("catalog", report)
        for row in rows:
            self.assertIn(row["attempt_id"], report)

    def test_duplicate_assignment_cannot_inflate_counts(self):
        rows = [attempt(1), attempt(2)]
        rows[1]["trial"] = rows[0]["trial"]
        self.analyze(rows, invalid=True)

    def test_truncated_baseline_cannot_improve_saved_completion_rate(self):
        rows = [attempt(1, "passed"), attempt(2)]
        self.analyze(rows)
        data = json.loads(self.path.read_text())
        data["attempts"].pop()
        self.path.write_text(json.dumps(data))
        self.invoke(invalid=True)

    def test_unmatched_data_cannot_inherit_a_paired_claim(self):
        self.analyze([attempt(1, "passed"), attempt(1, arm="candidate")], comparable=True)
        data = json.loads(self.path.read_text())
        data["attempts"][1]["trial"] = "trial-002"
        self.path.write_text(json.dumps(data))
        self.invoke(invalid=True)

    def test_failed_attempts_with_no_final_changes_distinguish_unknown_diff(self):
        rows = [attempt(1), attempt(2), attempt(3)]
        for row, count in zip(rows, (0, 0, None)):
            row["files_touched"] = count
            row["coverage"]["files_touched"] = "unknown" if count is None else "measured"
        report = self.analyze(rows)
        self.assertIn("2/3", report)
        self.assertRegex(report.lower(), "final diff|no (?:final |net )?(?:file |workspace )?changes")
        self.assertNotIn("never edited", report.lower())

    def test_local_task_name_can_contain_spaces(self):
        report = self.analyze([attempt(1, "passed", task="catalog pagination")])
        self.assertIn("catalog pagination", report)
        self.assertNotIn("candidate", report.lower())
