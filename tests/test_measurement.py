"""Shared per-attempt and paired measurement contracts for both runners."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class WorkspaceTests(unittest.TestCase):
    def test_final_diff_against_prepared_workspace(self):
        from harness_lab.measurement import snapshot, final_diff

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "setup").write_text("candidate skill\n")
            (root / "edit").write_text("keep\nold\n")
            (root / "remove").write_text("a\nb")
            (root / "binary").write_bytes(b"\0a")
            before = snapshot(root)
            (root / "setup").write_text("temporary")
            (root / "setup").write_text("candidate skill\n")
            (root / "edit").write_text("keep\nnew\nmore\n")
            (root / "remove").unlink()
            (root / "new").write_text("one")
            (root / "binary").write_bytes(b"\0b")
            diff = final_diff(before, root)
            self.assertEqual(diff["files_touched"], 4)
            self.assertEqual(diff["lines_added"], 3)
            self.assertEqual(diff["lines_deleted"], 3)
            self.assertEqual(diff["binary_files"], 1)

    def test_portable_final_diff_without_directory_descriptors(self):
        from harness_lab.measurement import snapshot, final_diff

        with tempfile.TemporaryDirectory() as tmp, patch("os.supports_dir_fd", set()):
            root = Path(tmp)
            before = snapshot(root)
            (root / "note").write_text("one")
            result = final_diff(before, root)
            self.assertEqual(result["files_touched"], 1)
            self.assertEqual(result["lines_added"], 1)

    def test_unsafe_final_file_never_follows_a_link(self):
        from harness_lab.measurement import snapshot, final_diff

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            outside = Path(tmp) / "private"
            outside.write_text("not a workspace file")
            before = snapshot(root)
            try:
                (root / "link").symlink_to(outside)
            except OSError:
                self.skipTest("symlinks unavailable")
            diff = final_diff(before, root)
            self.assertIsNone(diff["lines_added"])
            self.assertNotIn("private", repr(diff))

    def test_unchanged_files_are_measured_zero(self):
        from harness_lab.measurement import snapshot, final_diff

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(final_diff(snapshot(root), root)["files_touched"], 0)


def attempt(task, trial, status, *, tokens=10, cost=0.5, checks=1):
    return {"task": task, "trial": f"trial-{trial:03d}", "status": status, "tokens": tokens,
            "cost_usd": cost, "agent_seconds": trial, "tool_calls": None, "agent_turns": None,
            "tests": None if status == "error" else {"f2p": {"passed": checks, "total": 2},
                                                       "p2p": {"passed": 1, "total": 1}}}


class SummaryTests(unittest.TestCase):
    def test_infrastructure_timeouts_and_spend_are_in_denominator(self):
        from harness_lab.measurement import summary

        rows = [attempt("a", 2, "passed", tokens=30, checks=2), attempt("a", 1, "timeout", checks=2),
                attempt("b", 1, "passed", checks=2), attempt("b", 2, "error", tokens=None)]
        result = summary(rows)
        self.assertEqual(result["completion"], {"passed": 2, "total": 4})
        self.assertEqual(result["first_attempt"], {"passed": 1, "total": 2})
        self.assertEqual(result["timeouts"], 1)
        self.assertEqual(result["infrastructure_failures"], 1)
        self.assertEqual(result["cost_per_completion"], 1)
        for key, value in dict(n=3, median=10, min=10, max=30, total=50).items():
            self.assertEqual(result["tokens"][key], value)
        self.assertEqual(result["agent_seconds"]["total"], 6)
        self.assertEqual(result["tool_calls"]["n"], 0)
        self.assertIsNone(result["tool_calls"]["median"])

    def test_missing_spend_and_zero_completions_are_distinct(self):
        from harness_lab.measurement import summary

        failed = attempt("a", 1, "failed")
        self.assertEqual(summary([failed])["cost_usd"]["total"], 0.5)
        self.assertIsNone(summary([failed])["cost_per_completion"])
        partial = summary([failed, attempt("a", 2, "passed", cost=None)])
        self.assertIsNone(partial["cost_per_completion"])
        self.assertEqual(partial["cost_usd"]["n"], 1)

    def test_pair_by_task_and_repeat_before_calculating_differences(self):
        from harness_lab.measurement import paired

        left = [attempt("a", 1, "passed", tokens=10, checks=2), attempt("a", 2, "failed", tokens=80),
                attempt("a", 3, "failed", tokens=90)]
        right = [attempt("a", 2, "failed", tokens=10), attempt("a", 3, "failed", tokens=101),
                 attempt("a", 1, "failed", tokens=23)]
        result = paired(left, right)
        self.assertEqual(result["tokens"]["median"], 11)
        self.assertEqual(result["regressions"], ["a"])
        self.assertIsNone(result["tool_calls"])
        for bad in [dict(right[0], task="b"), dict(right[0], trial="trial-001"),
                    dict(right[0], tokens=None), dict(right[0], status="error")]:
            self.assertIsNone(paired(left, [bad, *right[1:]])["tokens"])


class ReportingTests(unittest.TestCase):
    def test_overlapping_perspectives_do_not_multiply_assignments(self):
        from harness_lab.reporting import build_report, render_measurements

        rows = [dict(attempt("a", 1, "failed", tokens=30), arm="baseline"),
                dict(attempt("b", 1, "passed", tokens=10), arm="baseline")]
        data = build_report(rows, comparable=False, task_perspectives={"a": ["ml", "ops"], "b": ["ops"]})
        self.assertEqual(data["arms"]["baseline"]["completion"], {"passed": 1, "total": 2})
        self.assertEqual(data["perspectives"]["ops"]["baseline"]["tokens"]["median"], 20)
        self.assertEqual(data["perspectives"]["ml"]["baseline"]["tokens"]["total"], 30)
        self.assertIn("ml", render_measurements(data, rows).lower())

    def test_partial_progress_cannot_become_delivery(self):
        from harness_lab.reporting import build_report, render_measurements

        rows = [dict(attempt("a", 1, "failed", checks=0), arm="baseline"),
                dict(attempt("a", 1, "failed", checks=1), arm="candidate")]
        data = build_report(rows, comparable=True)
        self.assertEqual(data["arms"]["candidate"]["completion"], {"passed": 0, "total": 1})
        self.assertEqual(data["tasks"]["a"]["baseline"]["cost_usd"]["total"], 0.5)
        self.assertEqual(data["paired"]["tokens"]["median"], 0)
        text = render_measurements(data, rows).lower()
        for term in ("verified completions", "0/1", "first attempt", "timeouts", "infrastructure",
                     "no verified delivery", "0.5", "final diff", "tool calls", "agent turns", "paired"):
            self.assertIn(term, text)
        self.assertLess(text.index("verified completions"), 300)
        self.assertIsNone(build_report(rows, comparable=False)["paired"])

    def test_exploratory_and_incomplete_metrics_cannot_earn_deltas(self):
        from harness_lab.reporting import build_report

        rows = [dict(attempt("a", 1, "passed", tokens=30, checks=2), arm="baseline"),
                dict(attempt("a", 1, "timeout", tokens=None), arm="candidate")]
        result = build_report(rows, comparable=True)
        self.assertEqual(result["paired"]["regressions"], ["a"])
        self.assertIsNone(result["paired"]["tokens"])
        self.assertEqual(result["arms"]["candidate"]["timeouts"], 1)
        self.assertIsNone(build_report(rows, comparable=False)["paired"])

    def test_safe_attempt_export(self):
        from harness_lab.reporting import public_attempt

        row = dict(attempt("a", 1, "error"), arm="baseline", error="SECRET",
                   prompt="SECRET", arbitrary_secret="SECRET", stderr="SECRET",
                   coverage={"quota": "unknown", "trace": "partial", "SECRET": "unknown"},
                   provenance={"inference_url": "SECRET"}, prompt_skills=[{"path": "SECRET"}])
        record = public_attempt(row)
        self.assertNotIn("SECRET", repr(record))
        self.assertEqual(record["coverage"], {"quota": "unknown", "trace": "partial"})
        self.assertEqual(record["status"], "error")
        self.assertEqual(record["task"], "a")
