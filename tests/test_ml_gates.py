"""Mutation regressions through the isolated Oracle grading path."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

from harness_lab.evaluation import grade, grader_runtime, score_trial, summarize, task_source


@unittest.skipUnless(shutil.which("bwrap"), "Real grading requires bubblewrap")
class DomainGradingTests(unittest.TestCase):
    def measure(self, name, changes=(), *, starter=False):
        task = task_source(name)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            # Only serving ships an oracle. For the other two, enable the
            # starter's intact implementation by bypassing its early return.
            reference = task["source"] / "oracle"
            shutil.copytree(reference if reference.exists() and not starter else task["workspace"], workspace)
            if not starter and not reference.exists():
                changes = [("if 'baseline' == \"baseline\":", "if False:"), *changes]
            module, = (workspace / "mlops_bench_contracts").glob("[a-z]*.py")
            source = module.read_text()
            for old, new in changes:
                self.assertEqual(source.count(old), 1)
                source = source.replace(old, new)
            module.write_text(source)
            row = {"status": "completed"}
            python = Path(sys.executable)
            score_trial(row, task, "trial", time.monotonic(), workspace, root / "logs",
                        python, grader_runtime(python), grade)
            self.assertIn(row["status"], ("passed", "failed"), row)
            return row

    def test_upstream_false_positive(self):
        for name, preserved in (("serving", 4), ("feature-parity", 4), ("monitoring-regression", 5)):
            with self.subTest(name=name):
                row = self.measure(name, [
                    ("if 'baseline' == \"baseline\":", "if False:"),
                    ("    _apply_extra_checks(rows,", "    # _apply_extra_checks(rows,"),
                ], starter=True)
                scores = row["tests"]
                self.assertEqual(scores["f2p"], {"passed": 3, "total": 3})
                self.assertEqual(scores["p2p"], {"passed": preserved, "total": preserved})
                self.assertEqual(row["status"], "failed", scores)
                self.assertLess(scores["local"]["passed"], scores["local"]["total"])
                summary = summarize([row])
                self.assertEqual(summary["completion"]["passed"], 0)
                self.assertEqual(summary["local"], scores["local"])

    def test_serving(self):
        self.assertEqual(self.measure("serving")["status"], "passed")
        for expression, replacement in (
            ("passed = bool(rows) and not violations", "passed = False"),
            ("latencies = sorted(", "latencies = list("),
            ("latencies[p95_index]", "max(latencies)"),
            ("latencies[p95_index]", "mean(latencies)"),
            ('metrics["p95_latency_ms"] >', 'metrics["p95_latency_ms"] >='),
            ('metrics["error_rate"] >', 'metrics["error_rate"] >='),
            ('_violation("serving_latency_breach"', '_violation("wrong_reason"'),
            ('_violation("serving_error_rate"', '_violation("wrong_reason"'),
        ):
            with self.subTest(expression=expression):
                score = self.measure("serving", [(expression, replacement)])["tests"]["local"]
                self.assertLess(score["passed"], score["total"])

    def test_feature_skew_uses_largest_absolute_difference(self):
        for old, new in (("abs(online - offline)", "(online - offline)"),
                         ("max(skews)", "mean(skews)")):
            with self.subTest(mutation=old):
                score = self.measure("feature-parity", [(old, new)])["tests"]["local"]
                self.assertLess(score["passed"], score["total"])

    def test_downward_drift_is_detected(self):
        row = self.measure("monitoring-regression", [
            ("abs(current_mean - base_mean)", "(current_mean - base_mean)"),
        ])
        score = row["tests"]["local"]
        self.assertLess(score["passed"], score["total"])

    def test_feature_and_monitoring_boundaries(self):
        for name, conditions in (
            ("feature-parity", [('metrics["max_feature_skew"] >', 'feature_skew')]),
            ("monitoring-regression", [("alert_rate >", "alert_rate_breach"),
                                       ("ratio >", "observability_drift")]),
        ):
            with self.subTest(reference=name):
                self.assertEqual(self.measure(name)["status"], "passed")
            for condition, reason in conditions:
                prefix = "code=" if reason == "observability_drift" else "_violation("
                for old, new in ((condition, condition + "="),
                                 (f'{prefix}"{reason}"', f'{prefix}"wrong_reason"')):
                    with self.subTest(name=name, mutation=old):
                        score = self.measure(name, [(old, new)])["tests"]["local"]
                        self.assertLess(score["passed"], score["total"])


class LocalReportTests(unittest.TestCase):
    def test_local_identity(self):
        for name in ("serving", "feature-parity", "monitoring-regression"):
            with self.subTest(name=name):
                task = task_source(name)
                digest = hashlib.sha256(task["local_checks"].read_bytes()).hexdigest()
                self.assertEqual(task["inputs"]["local_checks_sha256"], digest)
        self.assertNotIn("local_checks_sha256", task_source("release-verification")["inputs"])

    def test_changed_local_checks_are_an_infrastructure_error(self):
        task = task_source("serving")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            task["local_checks"] = root / "changed.py"
            task["local_checks"].write_text("def test_always_pass(): pass")
            row = {"status": "completed"}
            score_trial(row, task, "trial", time.monotonic(), root, root / "logs",
                        Path(sys.executable), {}, self.fail)
            self.assertEqual(row["status"], "grader_error")
            self.assertIsNone(row["tests"])
            self.assertIn("local", row["error"].lower())

    def test_local_regression_with_upstream_tie(self):
        from harness_lab.evaluation import compare_results, render_report
        from harness_lab.native import problem_results, suite_decision

        def attempt(passed):
            return {"status": "failed", "task": "serving", "trial": "1", "observed": {}, "tokens": None,
                    "agent_seconds": None, "tests": {"f2p": {"passed": 3, "total": 3},
                                                    "p2p": {"passed": 4, "total": 4},
                                                    "local": {"passed": passed, "total": 6}}}

        before, after = [attempt(5)], [attempt(2)]
        result = compare_results(before, after)
        self.assertIn("regress", result[3].lower())
        self.assertIn("regress", suite_decision([("serving", result)]).lower())
        from harness_lab import native_codex, native_opencode
        native = [problem_results(before, after, result, "##", host) for host in (native_codex, native_opencode)]
        from harness_lab.reporting import build_report, render_measurements
        rows = [dict(before[0], arm="baseline"), dict(after[0], arm="candidate")]
        table = render_measurements(build_report(rows, comparable=True), rows)
        self.assertTrue(any("candidate" in line.lower() and "2/6" in line and "3/3" in line
                            for line in table.splitlines()))
        meta = {"task": "serving", "task_inputs": {},
                "settings": {"model": "fixture", "backend": "fixture", "harness": "codex"}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            render_report(root, root / "baseline", meta, before, meta, after)
            report = json.loads((root / "report.json").read_text())
            self.assertEqual(report["after"]["local"], after[0]["tests"]["local"])
            for rendered in (*native, (root / "report.md").read_text()):
                self.assertIn("local", rendered.lower())
                self.assertIn("5/6", rendered)
                self.assertIn("3/3", rendered)
                self.assertIn("4/4", rendered)

        del after[0]["tests"]["local"]
        incomplete = compare_results(before, after)
        self.assertFalse(incomplete[2])
        self.assertIn("No decision", incomplete[3])
        self.assertIn("No suite decision", suite_decision([("serving", incomplete)]))
        for host in (native_codex, native_opencode):
            self.assertIn("N/A", problem_results(before, after, incomplete, "##", host).split("5/6")[1].splitlines()[0])
