"""Engineering Index selection, pinning and grading contracts."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from harness_lab import evaluation as ev
from harness_lab.native import grade_native


LOCAL = {"checkout-incident", "release-verification", "training-data-quality",
         "network-segmentation", "api-pagination"}
ML = ["serving", "feature-parity", "monitoring-regression"]
TERMINAL = {"regex-log", "raman-fitting", "constraints-scheduling"}


def ids(plan):
    return [task["id"] for task in plan["tasks"]]


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HARNESS_LAB_INFERENCE_URL=""))

    def preview(self, *args):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(ev.main(["--harness", "codex", "--dry-run", *args]), 0)
        return json.loads(output.getvalue())

    def copy_catalog(self):
        data = shutil.copytree(ev.DATA, self.root / "benchmarks")
        self.enterContext(patch.object(ev, "DATA", data))
        return data

    def test_pinned_releases(self):
        for benchmark, expected, subset in (
            ("harness-lab", LOCAL, False), ("mlops-bench", set(ML), True),
            ("terminal-bench-2", TERMINAL, True),
        ):
            with self.subTest(benchmark=benchmark):
                plan = self.preview("--benchmark", benchmark, "--repeats", "2")
                self.assertEqual(set(ids(plan)), expected)
                self.assertIs(plan["subset"], subset)
                self.assertEqual(plan["attempts"], len(expected) * 2)
                self.assertEqual(plan["repeats"], 2)
                self.assertEqual(plan["families"], len({row["family"] for row in plan["tasks"]}))
                for row in plan["tasks"]:
                    self.assertLessEqual({"source", "revision", "original_id", "area", "domain", "task_type",
                                          "difficulty", "perspectives", "runtime", "grader", "scoring", "split"},
                                         row.keys())
                    self.assertEqual(row["benchmark"], benchmark)
                    task = ev.task_source(row["id"])
                    self.assertEqual(task["index"], row)
                    self.assertEqual(row["grader"], task["grading"]["mode"])
                    files = {f["path"]: f["sha256"] for f in ev.inventory(task["source"])}
                    self.assertEqual(row["sha256"], ev.fingerprint(files))
                    if benchmark == "mlops-bench":
                        problem = ev.read_json(task["source"] / "problem.json")
                        self.assertEqual(row["original_id"], problem["instance_id"])
                        self.assertEqual(row["revision"], task["provenance"]["revision"])

    def test_composition(self):
        debugging = self.preview("--perspective", "debugging")
        self.assertGreaterEqual(len({row["source"] for row in debugging["tasks"]}), 2)
        self.assertTrue(debugging["subset"] and debugging["excluded"])
        ml = self.preview("--perspective", "ml")
        both = self.preview("--perspective", "ml,debugging,ml")
        self.assertEqual(set(ids(both)), set(ids(ml)) & set(ids(debugging)))
        self.assertGreater(both["attempts"], 0)
        self.assertEqual(both["attempts"], len(set(ids(both))) * 3)
        curated = self.preview("--task", "implement", "--perspective", "ml")
        self.assertEqual(ids(curated), ML)
        self.assertEqual(curated["families"], 1)
        self.assertEqual(ids(self.preview("--task", "release-verification")), ["release-verification"])

    def test_invalid_selection(self):
        for args in (
            ["--benchmark", "unknown"], ["--perspective", "ml,unknown"],
            ["--perspective", "ml,scheduling"], ["--perspective", "ml,,debugging"],
            ["--benchmark", "harness-lab", "--task", "serving"],
        ):
            with self.subTest(args=args), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exc:
                    self.preview(*args)
                self.assertEqual(exc.exception.code, 2)

    def test_terminal_imports(self):
        plan = self.preview("--benchmark", "terminal-bench-2")
        self.assertEqual({row["area"] for row in plan["tasks"]}, {"engineering", "science", "agentic-workflows"})
        for row in plan["tasks"]:
            task = ev.task_source(row["id"])
            self.assertEqual(row["revision"], "2fd12b88aafdd04a52c298e3940bcb189f9766d6")
            self.assertEqual(row["original_id"], row["id"])
            self.assertEqual(row["grader"], "data-only")
            self.assertNotIn("/app/", task["prompt"])
            self.assertTrue((task["source"] / "LICENSE").is_file())
            self.assertFalse((task["workspace"] / "solution").exists())

    def test_paired_preview_counts_attempts_not_families(self):
        (self.root / "SKILL.md").write_text("Example")
        args = ("--perspective", "debugging", "--repeats", "4")
        baseline = self.preview(*args)
        paired = self.preview(*args, "--change", "skill", str(self.root))
        self.assertEqual(paired["attempts"], 2 * baseline["attempts"])
        self.assertEqual(paired["attempts"], 8 * len(ids(paired)))
        self.assertEqual(paired["families"], baseline["families"])
        self.assertEqual(ids(paired), ids(baseline))

    def test_pinned_input_drift_is_rejected(self):
        task = ev.task_source("release-verification")
        cache = self.root / "isolated"
        copy = shutil.copytree(task["source"], cache / task["source"].name)
        (copy / "prompt.md").write_text("Different prompt")
        with patch.dict(os.environ, HARNESS_LAB_CACHE=str(cache), HARNESS_LAB_OFFLINE="1"):
            with self.assertRaisesRegex(ValueError, "changed|integrity|corrupt"):
                ev.task_source("release-verification")

    def test_unsolved_import_is_a_scored_failure(self):
        for name in sorted(TERMINAL):
            with self.subTest(name=name):
                task = ev.freeze_task(ev.task_source(name), self.root / name)
                row = {"status": "completed"}
                ev.score_trial(row, task, "trial-001", time.monotonic(), task["workspace"],
                               self.root / (name + "-scores"), sys.executable, {}, grade_native)
                self.assertEqual(row["status"], "failed", row)
                self.assertLess(row["tests"]["f2p"]["passed"], row["tests"]["f2p"]["total"])
                self.assertEqual(row["tests"].get("p2p", {}).get("total", 0), 0)
                self.assertIn("tied", ev.compare_results([row], [row])[-1].lower())

    def test_retagging_does_not_change_grading_identity(self):
        original = ev.task_source("release-verification")
        path = self.copy_catalog() / "index" / "harness-lab.json"
        manifest = ev.read_json(path)
        entry = next(row for row in manifest["tasks"] if row["id"] == original["name"])
        entry["perspectives"].append("new-view")
        ev.write_json(path, manifest)
        retagged = ev.task_source(original["name"])
        self.assertIn("new-view", retagged["index"]["perspectives"])
        self.assertEqual(retagged["inputs"], original["inputs"])

    def test_duplicate_upstream_problem_is_rejected(self):
        path = self.copy_catalog() / "index" / "mlops-bench.json"
        manifest = ev.read_json(path)
        manifest["tasks"].append(dict(manifest["tasks"][0], id="duplicate"))
        ev.write_json(path, manifest)
        with self.assertRaises(ValueError):
            ev.task_source("serving")

    def test_filtered_release_is_a_subset(self):
        plan = self.preview("--benchmark", "harness-lab", "--perspective", "ml")
        self.assertTrue(plan["subset"])
        self.assertEqual(set(ids(plan)), {"training-data-quality", "release-verification"})
        self.assertEqual(set(plan["excluded"]), LOCAL - set(ids(plan)))

    def test_endpoint_preview_counts_only_new_attempts(self):
        os.environ["HARNESS_LAB_INFERENCE_URL"] = "http://localhost:9000"
        (self.root / "SKILL.md").write_text("Example")
        plan = self.preview("--task", "release-verification", "--repeats", "3",
                            "--baseline", "prior", "--skill", str(self.root))
        self.assertEqual(plan["attempts"], 3)
        self.assertEqual(plan["arms"], ["candidate"])
