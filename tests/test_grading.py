"""No-inference regressions through the real sandboxed grading path."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from harness_lab.evaluation import execute_arm, grade, grader_runtime, task_source
from harness_lab.grading import GraderFailure, _Application


@unittest.skipUnless(shutil.which("bwrap"), "Real grading requires bubblewrap")
class GradingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.python = Path(sys.executable)
        cls.runtime = grader_runtime(cls.python)

    def _grade(self, root, task):
        return grade(root / "workspace", task["verifier"], root / "verifier",
                     self.python, self.runtime, mode=task["grading"]["mode"])

    def test_serving_starter_reference_and_invalid_submission(self):
        task = task_source("serving")
        expected = {"starter": (0, 4), "reference": (3, 4), "syntax": (0, 0)}
        for variant, (f2p, p2p) in expected.items():
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                shutil.copytree(task["workspace"], root / "workspace")
                target = root / "workspace/mlops_bench_contracts/serving_gate.py"
                if variant == "reference":
                    shutil.copy2(task["source"] / "oracle/mlops_bench_contracts/serving_gate.py", target)
                elif variant == "syntax":
                    target.write_text("def unfinished(\n")
                self.assertEqual(self._grade(root, task),
                                 {"f2p": {"passed": f2p, "total": 3}, "p2p": {"passed": p2p, "total": 4},
                                  "local": {"passed": 7 if variant == "reference" else 0, "total": 7}})

    def test_invalid_submission_is_a_measured_failure(self):
        task = task_source("serving")
        with tempfile.TemporaryDirectory() as temporary:
            def execute(**kwargs):
                (kwargs["workspace"] / "mlops_bench_contracts/serving_gate.py").write_text("def unfinished(\n")
                kwargs["output"].mkdir()
                return {"status": "completed", "agent_seconds": 1}
            with patch("harness_lab.execution.execute_trial", side_effect=execute):
                _, rows = execute_arm(Path(temporary) / "arm", task, {"harness": "codex", "repeats": 1},
                                      None, self.python, self.runtime)
            self.assertEqual(rows[0]["status"], "failed")
            self.assertEqual(rows[0]["execution_status"], "completed")
            self.assertEqual(rows[0]["tests"], {"f2p": {"passed": 0, "total": 3},
                                               "p2p": {"passed": 0, "total": 4},
                                               "local": {"passed": 0, "total": 7}})
            self.assertNotIn("error", rows[0])

    def test_serving_preserves_module_state_within_each_group(self):
        task = task_source("serving")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(task["workspace"], root / "workspace")
            # An ordinary implementation bug must remain observable after the
            # call; a fresh process for every API request would hide this.
            reference = (task["source"] / "oracle/mlops_bench_contracts/serving_gate.py").read_text()
            (root / "workspace/mlops_bench_contracts/serving_gate.py").write_text(
                reference.replace("active = dict(DEFAULT_THRESHOLDS)", "active = DEFAULT_THRESHOLDS"))
            self.assertEqual(self._grade(root, task), {"f2p": {"passed": 3, "total": 3},
                                                      "p2p": {"passed": 3, "total": 4},
                                                      "local": {"passed": 7, "total": 7}})

    def test_serving_call_exception_does_not_poison_later_checks(self):
        task = task_source("serving")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(task["workspace"], root / "workspace")
            reference = (task["source"] / "oracle/mlops_bench_contracts/serving_gate.py").read_text()
            (root / "workspace/mlops_bench_contracts/serving_gate.py").write_text(
                reference + "\ndef describe_contract():\n    raise ValueError('metadata unavailable')\n")
            self.assertEqual(self._grade(root, task), {"f2p": {"passed": 3, "total": 3},
                                                      "p2p": {"passed": 3, "total": 4},
                                                      "local": {"passed": 7, "total": 7}})

    def test_release_data_only_starter_and_reference(self):
        source = Path(__file__).resolve().parents[1] / "benchmarks/release-verification"
        if not source.is_dir():
            self.skipTest("Release-verification fixture is available only in a checkout")
        task = task_source(str(source))
        for reference in (False, True):
            with self.subTest(reference=reference), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                shutil.copytree(task["workspace"], root / "workspace")
                # Data-only grading must not import unrelated workspace Python.
                (root / "workspace/pytest.py").write_text("def unfinished(\n")
                if reference:
                    (root / "workspace/verdict.json").write_text(json.dumps({
                        "decision": "hold", "mismatched_ids": ["risk-model"]}))
                self.assertEqual(self._grade(root, task), {"f2p": {"passed": 2 if reference else 0, "total": 2},
                                                          "p2p": {"passed": 3, "total": 3}})

    def test_custom_verifier_keeps_imports_support_files_and_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            task_root = root / "task"
            workspace, verifier = task_root / "workspace", task_root / "verifier"
            workspace.mkdir(parents=True)
            verifier.mkdir()
            (task_root / "prompt.md").write_text("A custom Python task.")
            (workspace / "implementation.py").write_text("VALUE = 7\n")
            (verifier / "support.py").write_text("EXPECTED = 7\n")
            (verifier / "test_f2p.py").write_text(
                "import pytest\nfrom pathlib import Path\nfrom implementation import VALUE\n"
                "from support import EXPECTED\n@pytest.mark.parametrize('value', [7, 7])\n"
                "def test_custom(value):\n    assert VALUE == EXPECTED == value\n"
                "    Path('written.txt').write_text('kept across groups')\n")
            (verifier / "test_p2p.py").write_text(
                "from pathlib import Path\ndef test_preserved():\n"
                "    assert Path('written.txt').read_text() == 'kept across groups'\n")
            task = task_source(str(task_root))
            shutil.copytree(workspace, root / "workspace")
            self.assertEqual(self._grade(root, task), {"f2p": {"passed": 2, "total": 2},
                                                      "p2p": {"passed": 1, "total": 1}})

    def test_trusted_verifier_collection_fault_is_infrastructure(self):
        task = task_source("serving")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(task["workspace"], root / "workspace")
            shutil.copytree(task["verifier"], root / "tests")
            (root / "tests/test_f2p.py").write_text("def broken_verifier(\n")
            with self.assertRaisesRegex(ValueError, "Verifier f2p failed"):
                self._grade(root, {**task, "verifier": root / "tests"})

    def test_trusted_interpreter_launch_fault_is_infrastructure(self):
        task = task_source("serving")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(task["workspace"], root / "workspace")
            runtime = {**self.runtime, "base_executable": str(Path(self.runtime["base_prefix"]) / "missing-python")}
            with self.assertRaisesRegex(ValueError, "Verifier f2p failed"):
                grade(root / "workspace", task["verifier"], root / "verifier", self.python, runtime,
                      mode=task["grading"]["mode"])

    def test_nested_sandbox_startup_failure_is_infrastructure(self):
        with tempfile.TemporaryDirectory() as temporary:
            # The launch failed before the trusted worker handshake. No
            # submission has run, so this must not become a failed test score.
            process = subprocess.Popen(["/usr/bin/false"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, bufsize=0)
            with patch("harness_lab.grading.tempfile.mkdtemp", return_value=temporary), \
                    patch("harness_lab.grading.subprocess.Popen", return_value=process):
                with self.assertRaisesRegex(GraderFailure, "before startup"):
                    _Application("serving-rpc-v1")


if __name__ == "__main__":
    unittest.main()
