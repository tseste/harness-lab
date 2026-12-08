"""Bundle the manifest's canonical source files without maintaining copied assets."""

import json
from pathlib import Path
import shutil

from setuptools import setup
from setuptools.command.build_py import build_py

ROOT = Path(__file__).parent


class BuildPublished(build_py):
    def run(self):
        super().run()
        manifest_path = ROOT / "setups/manifest.json"
        manifest = json.loads(manifest_path.read_text())
        published = Path(self.build_lib) / "harness_lab/data/published"
        if published.exists():
            shutil.rmtree(published)
        paths = {"setups/manifest.json"}
        paths.update(entry["source"] for entry in manifest["shared_files"])
        for entry in manifest["harnesses"].values():
            paths.add(entry["manifest"])
            host = json.loads((ROOT / entry["manifest"]).read_text())
            paths.update(item["source"] for item in host["files"])
        for relative in paths:
            destination = published / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, destination)
        benchmarks = Path(self.build_lib) / "harness_lab/data/benchmarks"
        if benchmarks.exists():
            shutil.rmtree(benchmarks)
        shutil.copytree(ROOT / "benchmarks/serving", benchmarks / "serving",
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))


setup(cmdclass={"build_py": BuildPublished})
