"""Exercise the published pilot command without downloading tasks or running a model."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


class DocumentationTests(unittest.TestCase):
    def test_pilot_reproduction_selects_pinned_task(self):
        root = Path(__file__).resolve().parents[1]
        guide = root / "research/2026-12-08-verification-methodology/README.md"
        command = guide.read_text().split("## Reproduce the comparison")[1].split("harness-lab eval ", 1)[1]
        args = shlex.split(command.split("```", 1)[0].replace("\\\n", " "))
        with tempfile.TemporaryDirectory() as tmp:
            skill = Path(tmp) / "verification-methodology"
            skill.mkdir()
            (skill / "SKILL.md").write_text("fixture")
            run = subprocess.run([sys.executable, "-I", "-m", "harness_lab", "eval", *args, "--dry-run"],
                                 cwd=tmp, capture_output=True, text=True,
                                 env={**os.environ, "HARNESS_LAB_INFERENCE_URL": "http://127.0.0.1:49189/v1",
                                      "HARNESS_LAB_OFFLINE": "1"})
            self.assertEqual(run.returncode, 0, run.stderr)
            plan = json.loads(run.stdout)
            self.assertEqual([task["id"] for task in plan["tasks"]], ["release-verification"])
            self.assertEqual(plan["attempts"], 6)
