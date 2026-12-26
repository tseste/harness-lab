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
    def test_pilot_rerun_selects_pinned_task(self):
        root = Path(__file__).resolve().parents[1]
        guide = root / "research/2026-12-08-verification-methodology/README.md"
        command = guide.read_text().split("## Rerun the comparison")[1].split("harness-lab eval ", 1)[1]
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

    def test_quickstart_separates_evaluation_preparation_from_build_installation(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()
        commands = [shlex.split(line) for line in readme.splitlines()
                    if line.startswith(("harness-lab setup ", "harness-lab apply "))]
        setup = ["harness-lab", "setup", "codex"]
        apply = ["harness-lab", "apply", "--harness", "codex", "builds/staff-engineer"]
        self.assertIn(setup, commands)
        self.assertIn(apply, commands)
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            env = dict(os.environ, HARNESS_LAB_CACHE=str(Path(tmp) / "cache"))
            for command in (setup, apply):
                result = subprocess.run([sys.executable, "-I", "-m", "harness_lab", *command[1:]],
                                        cwd=project, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == setup:
                    self.assertEqual(list(project.iterdir()), [])
                else:
                    self.assertTrue((project / ".codex/harness-lab/setup.json").is_file())

    def test_pages_planner_matches_engineering_index(self):
        from harness_lab.index import load_registry

        root = Path(__file__).resolve().parents[1]
        html = (root / "docs/index.html").read_text(encoding="utf-8")
        catalog = json.loads(html.split('<script type="application/json" id="catalog">')[1].split('</script>')[0])
        registry = load_registry(root / "benchmarks/index")
        expected = [[name, row["benchmark"], row["perspectives"], row["grader"] != "data-only"]
                    for name, row in registry.items()]
        self.assertCountEqual(catalog, expected)
